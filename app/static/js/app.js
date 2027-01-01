/**
 * HEIC2ANY — Modular Frontend Controller
 * Handles unlimited drag-and-drop uploads, mobile pickers, client-side previews,
 * sequential shared-job batch conversion & image compression with live progress,
 * individual/ZIP downloads, instant file deletion, mobile navigation, and cancel.
 */
(function () {
  "use strict";

  // ------------------------------------------------------------------
  // Mobile Navigation
  // ------------------------------------------------------------------
  const navToggle = document.getElementById("nav-toggle");
  const siteNav = document.getElementById("site-nav");
  if (navToggle && siteNav) {
    navToggle.addEventListener("click", function () {
      const isOpen = siteNav.classList.toggle("open");
      navToggle.setAttribute("aria-expanded", String(isOpen));
    });
    siteNav.querySelectorAll("a").forEach(function (link) {
      link.addEventListener("click", function () {
        siteNav.classList.remove("open");
        navToggle.setAttribute("aria-expanded", "false");
      });
    });
  }

  // Exit early on secondary pages (About, Privacy, Terms, etc.)
  const dropZone = document.getElementById("drop-zone");
  const fileInput = document.getElementById("file-input");
  if (!dropZone || !fileInput) {
    return;
  }

  // ------------------------------------------------------------------
  // App Config (read from server-rendered data attributes)
  // ------------------------------------------------------------------
  const rootEl = document.getElementById("converter-app");
  const MAX_FILE_SIZE_MB = Number(rootEl?.dataset.maxFileMb || 25);
  // 0 = unlimited images per batch
  const MAX_BATCH_SIZE = Number(rootEl?.dataset.maxBatchSize ?? 0);
  const RETENTION_MINUTES = Number(rootEl?.dataset.retentionMinutes || 15);
  const MAX_FILE_SIZE_BYTES = MAX_FILE_SIZE_MB * 1024 * 1024;
  const ALLOWED_EXTS = new Set([
    ".heic", ".heif", ".heics", ".heifs", ".hif",
    ".jpg", ".jpeg", ".png", ".webp"
  ]);

  // ------------------------------------------------------------------
  // DOM References
  // ------------------------------------------------------------------
  const browseBtn = document.getElementById("browse-btn");
  const androidBrowseBtn = document.getElementById("android-browse-btn");
  const addMoreBtn = document.getElementById("add-more-btn");
  const clearAllBtn = document.getElementById("clear-all-btn");
  const workbenchPanel = document.getElementById("workbench-panel");
  const fileListEl = document.getElementById("file-list");
  const fileCountEl = document.getElementById("file-count");
  const formatSelect = document.getElementById("output-format");
  const qualitySlider = document.getElementById("quality-slider");
  const qualityBadge = document.getElementById("quality-badge");
  const compressToggle = document.getElementById("compress-toggle");
  const presetButtons = Array.from(document.querySelectorAll(".preset-btn"));
  const maxWidthSelect = document.getElementById("max-width-select");
  const convertBtn = document.getElementById("convert-btn");
  const cancelBtn = document.getElementById("cancel-btn");
  const progressWrap = document.getElementById("progress-wrap");
  const progressLabel = document.getElementById("progress-label");
  const progressPct = document.getElementById("progress-pct");
  const progressBar = document.getElementById("progress-bar");
  const alertBox = document.getElementById("alert-box");
  const resultsToolbar = document.getElementById("results-toolbar");
  const resultsSummary = document.getElementById("results-summary");
  const downloadZipBtn = document.getElementById("download-zip-btn");
  const deleteNowBtn = document.getElementById("delete-now-btn");

  // ------------------------------------------------------------------
  // State
  // ------------------------------------------------------------------
  /** @type {Array<{id: string, file: File, previewUrl: string | null, status: string, result: object | null}>} */
  let queue = [];
  let activeJobId = null;
  let activeZipUrl = null;
  let isConverting = false;
  let cancelRequested = false;
  let nextUid = 1;

  // ------------------------------------------------------------------
  // Utilities
  // ------------------------------------------------------------------
  function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "0 B";
    const units = ["B", "KB", "MB", "GB"];
    let val = bytes;
    let idx = 0;
    while (val >= 1024 && idx < units.length - 1) {
      val /= 1024;
      idx += 1;
    }
    return idx === 0 ? `${Math.round(val)} ${units[idx]}` : `${val.toFixed(val < 100 ? 1 : 0)} ${units[idx]}`;
  }

  function getExt(filename) {
    const dot = filename.lastIndexOf(".");
    return dot >= 0 ? filename.slice(dot).toLowerCase() : "";
  }

  function showAlert(message, type) {
    if (!alertBox) return;
    alertBox.hidden = false;
    alertBox.className = `alert ${type === "success" ? "alert-success" : "alert-error"}`;
    alertBox.innerHTML = "";

    const msgSpan = document.createElement("span");
    msgSpan.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "alert-close";
    closeBtn.setAttribute("aria-label", "Dismiss message");
    closeBtn.textContent = "×";
    closeBtn.addEventListener("click", hideAlert);

    alertBox.appendChild(msgSpan);
    alertBox.appendChild(closeBtn);
  }

  function hideAlert() {
    if (!alertBox) return;
    alertBox.hidden = true;
    alertBox.innerHTML = "";
  }

  function revokeItemPreview(item) {
    if (item && item.previewUrl) {
      try {
        URL.revokeObjectURL(item.previewUrl);
      } catch (_err) {
        // Ignore
      }
      item.previewUrl = null;
    }
  }

  function syncPresetButtons() {
    if (!qualitySlider || !compressToggle) return;
    const q = Number(qualitySlider.value);
    const comp = Boolean(compressToggle.checked);
    presetButtons.forEach(function (btn) {
      const btnQ = Number(btn.dataset.quality);
      const btnComp = btn.dataset.compress === "true";
      btn.classList.toggle("active", q === btnQ && comp === btnComp);
      btn.disabled = isConverting;
    });
  }

  function updateQualityUI() {
    if (!formatSelect || !qualitySlider || !qualityBadge) return;
    const fmt = formatSelect.value.toUpperCase();
    const q = Number(qualitySlider.value);
    const comp = Boolean(compressToggle && compressToggle.checked);

    // Allow slider on PNG when compression is enabled (triggers palette quantization <= 75)
    if (fmt === "PNG" && !comp) {
      qualitySlider.disabled = true;
      qualityBadge.textContent = "Lossless PNG";
    } else {
      qualitySlider.disabled = isConverting;
      if (fmt === "PNG" && comp) {
        qualityBadge.textContent = q <= 75 ? `${q}% · Quantized` : `${q}% · Lossless`;
      } else if (fmt === "WEBP" && q === 100 && !comp) {
        qualityBadge.textContent = "100% Lossless";
      } else if (q >= 90 && !comp) {
        qualityBadge.textContent = `${q}% · Best`;
      } else if (q >= 70) {
        qualityBadge.textContent = `${q}% · Balanced`;
      } else if (q >= 45) {
        qualityBadge.textContent = `${q}% · Small`;
      } else {
        qualityBadge.textContent = `${q}% · Max Compress`;
      }
    }

    syncPresetButtons();
  }

  function setControlsDisabled(disabled) {
    if (convertBtn) convertBtn.disabled = disabled || queue.length === 0;
    if (addMoreBtn) addMoreBtn.disabled = disabled;
    if (clearAllBtn) clearAllBtn.disabled = disabled;
    if (formatSelect) formatSelect.disabled = disabled;
    if (compressToggle) compressToggle.disabled = disabled;
    if (maxWidthSelect) maxWidthSelect.disabled = disabled;
    if (cancelBtn) {
      cancelBtn.hidden = !disabled;
      cancelBtn.disabled = !disabled;
    }
    updateQualityUI();
  }

  function setProgress(pct, labelText) {
    if (!progressWrap || !progressBar || !progressLabel || !progressPct) return;
    progressWrap.hidden = false;
    const clamped = Math.max(0, Math.min(100, Math.round(pct)));
    progressBar.style.width = `${clamped}%`;
    progressPct.textContent = `${clamped}%`;
    progressLabel.textContent = labelText;
  }

  function hideProgress() {
    if (!progressWrap) return;
    progressWrap.hidden = true;
    if (progressBar) progressBar.style.width = "0%";
  }

  // ------------------------------------------------------------------
  // Adding & Removing Files (Unlimited when MAX_BATCH_SIZE === 0)
  // ------------------------------------------------------------------
  function addFiles(fileList) {
    if (isConverting || !fileList || fileList.length === 0) return;
    hideAlert();

    const rejected = [];
    let added = 0;

    Array.from(fileList).forEach(function (file) {
      if (MAX_BATCH_SIZE > 0 && queue.length >= MAX_BATCH_SIZE) {
        rejected.push(`${file.name} (batch limit of ${MAX_BATCH_SIZE} reached)`);
        return;
      }

      const ext = getExt(file.name);
      if (!ALLOWED_EXTS.has(ext)) {
        rejected.push(`${file.name} (unsupported format)`);
        return;
      }

      if (file.size === 0) {
        rejected.push(`${file.name} (empty file)`);
        return;
      }

      if (file.size > MAX_FILE_SIZE_BYTES) {
        rejected.push(`${file.name} (exceeds ${MAX_FILE_SIZE_MB} MB limit)`);
        return;
      }

      // Skip obvious duplicate file selected twice
      const isDup = queue.some(function (q) {
        return q.file.name === file.name && q.file.size === file.size && q.file.lastModified === file.lastModified;
      });
      if (isDup) return;

      let previewUrl = null;
      // Avoid creating too many simultaneous object URLs on huge batches (>60 files)
      // to keep low-end Android phones smooth and prevent memory pressure.
      if (queue.length < 60) {
        try {
          previewUrl = URL.createObjectURL(file);
        } catch (_err) {
          previewUrl = null;
        }
      }

      queue.push({
        id: `item-${nextUid++}`,
        file: file,
        previewUrl: previewUrl,
        status: "pending",
        result: null,
      });
      added += 1;
    });

    if (added > 0) {
      activeJobId = null;
      activeZipUrl = null;
      if (resultsToolbar) resultsToolbar.hidden = true;
      hideProgress();
    }

    if (rejected.length > 0) {
      const sample = rejected.slice(0, 3).join(", ");
      const more = rejected.length > 3 ? ` and ${rejected.length - 3} more` : "";
      showAlert(`Skipped: ${sample}${more}.`, "error");
    }

    fileInput.value = "";
    renderQueue();
  }

  function removeItem(itemId) {
    if (isConverting) return;
    const idx = queue.findIndex(function (q) { return q.id === itemId; });
    if (idx === -1) return;
    revokeItemPreview(queue[idx]);
    queue.splice(idx, 1);
    if (queue.length === 0) {
      clearAll(false);
    } else {
      renderQueue();
    }
  }

  function clearAll(resetAlert) {
    if (isConverting) return;
    queue.forEach(revokeItemPreview);
    queue = [];
    activeJobId = null;
    activeZipUrl = null;
    if (resultsToolbar) resultsToolbar.hidden = true;
    hideProgress();
    if (resetAlert !== false) hideAlert();
    renderQueue();
  }

  function buildRowElement(item) {
    const row = document.createElement("div");
    row.className = "file-item";
    row.dataset.itemId = item.id;

    // Thumbnail
    const thumb = document.createElement("div");
    thumb.className = "file-thumb";
    const extLabel = (getExt(item.file.name).replace(".", "") || "IMG").toUpperCase();

    const thumbSrc =
      item.result && item.result.success && item.result.preview_url
        ? item.result.preview_url
        : item.previewUrl;

    if (thumbSrc) {
      const img = document.createElement("img");
      img.src = thumbSrc;
      img.alt = `Preview of ${item.file.name}`;
      img.loading = "lazy";
      img.onerror = function () {
        thumb.innerHTML = "";
        thumb.textContent = extLabel;
      };
      thumb.appendChild(img);
    } else {
      thumb.textContent = extLabel;
    }

    // Meta
    const meta = document.createElement("div");
    meta.className = "file-meta";

    const nameEl = document.createElement("p");
    nameEl.className = "file-name";
    nameEl.textContent = item.file.name;
    nameEl.title = item.file.name;

    const subEl = document.createElement("p");
    subEl.className = "file-sub";

    if (item.status === "processing") {
      const proc = document.createElement("span");
      proc.className = "status-processing";
      proc.textContent = `${formatBytes(item.file.size)} · Processing…`;
      subEl.appendChild(proc);
    } else if (item.result) {
      if (item.result.success) {
        const info = document.createElement("span");
        info.className = "status-ok";
        info.textContent = `${item.result.original_size_label} → ${item.result.converted_size_label}`;
        subEl.appendChild(info);

        if (item.result.size_change_percent > 0) {
          const badge = document.createElement("span");
          badge.className = "savings-badge";
          badge.textContent = `-${item.result.size_change_percent}%`;
          subEl.appendChild(badge);
        } else if (item.result.size_change_percent < 0) {
          const badge = document.createElement("span");
          badge.className = "size-neutral";
          badge.textContent = `+${Math.abs(item.result.size_change_percent)}%`;
          subEl.appendChild(badge);
        }

        if (item.result.width && item.result.height) {
          const dim = document.createElement("span");
          dim.textContent = `${item.result.width}×${item.result.height}`;
          subEl.appendChild(dim);
        }
      } else {
        const errSpan = document.createElement("span");
        errSpan.className = "status-err";
        errSpan.textContent = item.result.error || "Conversion failed";
        subEl.appendChild(errSpan);
      }
    } else {
      const sizeSpan = document.createElement("span");
      sizeSpan.textContent = `${formatBytes(item.file.size)} · Ready`;
      subEl.appendChild(sizeSpan);
    }

    meta.appendChild(nameEl);
    meta.appendChild(subEl);

    // Actions
    const actions = document.createElement("div");
    actions.className = "file-actions";

    if (item.result && item.result.success && item.result.download_url) {
      const dl = document.createElement("a");
      dl.className = "btn btn-soft btn-sm";
      dl.href = item.result.download_url;
      dl.setAttribute("download", item.result.download_name || "");
      dl.textContent = "Download";
      actions.appendChild(dl);
    }

    if (!isConverting) {
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "icon-btn";
      rm.setAttribute("aria-label", `Remove ${item.file.name}`);
      rm.title = "Remove";
      rm.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M18 6 6 18M6 6l12 12"/></svg>`;
      rm.addEventListener("click", function () {
        removeItem(item.id);
      });
      actions.appendChild(rm);
    }

    row.appendChild(thumb);
    row.appendChild(meta);
    row.appendChild(actions);
    return row;
  }

  function updateRowElement(item) {
    if (!fileListEl) return;
    const existing = fileListEl.querySelector(`[data-item-id="${item.id}"]`);
    const fresh = buildRowElement(item);
    if (existing) {
      fileListEl.replaceChild(fresh, existing);
    } else {
      fileListEl.appendChild(fresh);
    }
  }

  function renderQueue() {
    if (!workbenchPanel || !fileListEl || !fileCountEl) return;

    if (queue.length === 0) {
      workbenchPanel.hidden = true;
      fileListEl.innerHTML = "";
      return;
    }

    workbenchPanel.hidden = false;
    const totalBytes = queue.reduce(function (sum, item) { return sum + item.file.size; }, 0);
    fileCountEl.textContent = `${queue.length} ${queue.length === 1 ? "image" : "images"} · ${formatBytes(totalBytes)}`;

    const frag = document.createDocumentFragment();
    queue.forEach(function (item) {
      frag.appendChild(buildRowElement(item));
    });
    fileListEl.innerHTML = "";
    fileListEl.appendChild(frag);
    setControlsDisabled(isConverting);
  }

  // ------------------------------------------------------------------
  // Sequential Unlimited Batch Processing (Shared job_id for single ZIP)
  // ------------------------------------------------------------------
  function uploadSingleFile(item, options, onUploadProgress) {
    return new Promise(function (resolve) {
      const formData = new FormData();
      formData.append("files", item.file, item.file.name);
      formData.append("output_format", options.outputFormat);
      formData.append("quality", String(options.quality));
      formData.append("compress", options.compress ? "true" : "false");
      formData.append("max_width", String(options.maxWidth));
      if (activeJobId) {
        formData.append("job_id", activeJobId);
      }

      const xhr = new XMLHttpRequest();
      xhr.open("POST", "/api/convert", true);
      xhr.responseType = "json";

      xhr.upload.addEventListener("progress", function (event) {
        if (event.lengthComputable && typeof onUploadProgress === "function") {
          onUploadProgress(event.loaded / event.total);
        }
      });

      xhr.addEventListener("load", function () {
        let data = xhr.response;
        if (typeof data === "string") {
          try { data = JSON.parse(data); } catch (_err) { data = null; }
        }
        resolve({ ok: xhr.status >= 200 && xhr.status < 300 && Boolean(data), data: data, status: xhr.status });
      });

      xhr.addEventListener("error", function () {
        resolve({ ok: false, data: null, status: 0 });
      });

      xhr.send(formData);
    });
  }

  async function startConversion() {
    if (isConverting || queue.length === 0) return;

    hideAlert();
    isConverting = true;
    cancelRequested = false;
    activeJobId = null;
    activeZipUrl = null;
    if (resultsToolbar) resultsToolbar.hidden = true;

    queue.forEach(function (item) {
      item.status = "pending";
      item.result = null;
    });
    renderQueue();

    const options = {
      outputFormat: formatSelect ? formatSelect.value : "JPG",
      quality: qualitySlider ? Number(qualitySlider.value) : 92,
      compress: Boolean(compressToggle && compressToggle.checked),
      maxWidth: maxWidthSelect ? Number(maxWidthSelect.value) : 0,
    };

    const total = queue.length;
    let succeeded = 0;
    let failed = 0;
    let totalInBytes = 0;
    let totalOutBytes = 0;

    setProgress(0, `Starting batch of ${total} ${total === 1 ? "image" : "images"}…`);

    for (let i = 0; i < total; i += 1) {
      if (cancelRequested) break;

      const item = queue[i];
      item.status = "processing";
      updateRowElement(item);

      const basePct = (i / total) * 100;
      const slicePct = 100 / total;
      setProgress(basePct, `Processing ${i + 1} of ${total}: ${item.file.name}`);

      const resp = await uploadSingleFile(item, options, function (ratio) {
        setProgress(
          basePct + ratio * slicePct * 0.7,
          `Processing ${i + 1} of ${total}: ${item.file.name}`
        );
      });

      item.status = "done";

      if (resp.ok && resp.data) {
        if (resp.data.job_id) {
          activeJobId = resp.data.job_id;
        }
        if (resp.data.zip_url) {
          activeZipUrl = resp.data.zip_url;
        }
        const fileResult = Array.isArray(resp.data.files) ? resp.data.files[0] : null;
        if (fileResult && fileResult.success) {
          item.result = fileResult;
          succeeded += 1;
          totalInBytes += Number(fileResult.original_size || 0);
          totalOutBytes += Number(fileResult.converted_size || 0);
        } else {
          item.result = fileResult || { success: false, error: "Conversion failed." };
          failed += 1;
        }
      } else {
        const msg =
          (resp.data && resp.data.error && resp.data.error.message) ||
          (resp.status === 429
            ? "Rate limit reached. Please pause briefly and try again."
            : "Network or server error while processing this image.");
        item.result = { success: false, error: msg };
        failed += 1;
      }

      updateRowElement(item);
      setProgress(((i + 1) / total) * 100, `Processed ${i + 1} of ${total}…`);
    }

    isConverting = false;
    const wasCancelled = cancelRequested;
    cancelRequested = false;

    const statusText = wasCancelled
      ? `Stopped: ${succeeded} processed, ${failed} failed.`
      : failed > 0
        ? `Finished: ${succeeded} processed, ${failed} failed.`
        : `All ${succeeded} ${succeeded === 1 ? "image" : "images"} ready!`;

    setProgress(wasCancelled ? (succeeded + failed) / Math.max(total, 1) * 100 : 100, statusText);

    if (succeeded > 0 && resultsToolbar && resultsSummary) {
      resultsToolbar.hidden = false;
      const savedBytes = totalInBytes - totalOutBytes;
      let summaryText = `${succeeded} processed`;
      if (totalInBytes > 0) {
        if (savedBytes > 0) {
          const pctSaved = Math.round((savedBytes / totalInBytes) * 100);
          summaryText += ` · ${formatBytes(totalInBytes)} → ${formatBytes(totalOutBytes)} (-${pctSaved}% saved)`;
        } else {
          summaryText += ` · ${formatBytes(totalInBytes)} → ${formatBytes(totalOutBytes)}`;
        }
      }
      summaryText += `. Auto-deletes in ${RETENTION_MINUTES} min.`;
      resultsSummary.textContent = summaryText;

      if (downloadZipBtn) {
        if (activeZipUrl) {
          downloadZipBtn.href = activeZipUrl;
          downloadZipBtn.hidden = succeeded < 2;
        } else {
          downloadZipBtn.hidden = true;
        }
      }
      if (deleteNowBtn) {
        deleteNowBtn.hidden = !activeJobId;
        deleteNowBtn.disabled = false;
      }
    }

    if (succeeded === 0 && !wasCancelled) {
      showAlert("None of the uploaded files could be processed. Check individual errors below.", "error");
    }

    // Re-render once at end so remove buttons return cleanly
    renderQueue();
  }

  function deleteServerFilesNow() {
    if (!activeJobId) return;
    if (deleteNowBtn) deleteNowBtn.disabled = true;

    fetch(`/api/jobs/${encodeURIComponent(activeJobId)}`, { method: "DELETE" })
      .then(function (resp) { return resp.json(); })
      .then(function () {
        activeJobId = null;
        activeZipUrl = null;
        if (resultsToolbar) resultsToolbar.hidden = true;
        queue.forEach(function (item) { item.result = null; item.status = "pending"; });
        hideProgress();
        showAlert("Your converted files have been permanently deleted from the server.", "success");
        renderQueue();
      })
      .catch(function () {
        if (deleteNowBtn) deleteNowBtn.disabled = false;
        showAlert("Could not confirm deletion. Files will still auto-delete automatically.", "error");
      });
  }

  // ------------------------------------------------------------------
  // Event Listeners
  // ------------------------------------------------------------------
  function openFilePicker() {
    if (!isConverting) fileInput.click();
  }

  dropZone.addEventListener("click", function (event) {
    if (event.target.closest("button")) return;
    openFilePicker();
  });
  dropZone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openFilePicker();
    }
  });

  if (browseBtn) browseBtn.addEventListener("click", openFilePicker);
  if (androidBrowseBtn) {
    androidBrowseBtn.addEventListener("click", function () {
      document.getElementById("converter-app")?.scrollIntoView({ behavior: "smooth" });
      setTimeout(openFilePicker, 250);
    });
  }
  if (addMoreBtn) addMoreBtn.addEventListener("click", openFilePicker);
  if (clearAllBtn) clearAllBtn.addEventListener("click", function () { clearAll(true); });
  if (convertBtn) convertBtn.addEventListener("click", startConversion);
  if (cancelBtn) {
    cancelBtn.addEventListener("click", function () {
      if (!isConverting) return;
      cancelRequested = true;
      cancelBtn.disabled = true;
      setProgress(
        Number(progressBar?.style.width.replace("%", "") || 0),
        "Stopping after current image finishes…"
      );
    });
  }
  if (deleteNowBtn) deleteNowBtn.addEventListener("click", deleteServerFilesNow);

  fileInput.addEventListener("change", function () {
    addFiles(fileInput.files);
  });

  // Drag-and-drop
  ["dragenter", "dragover"].forEach(function (evtName) {
    dropZone.addEventListener(evtName, function (event) {
      event.preventDefault();
      event.stopPropagation();
      if (!isConverting) dropZone.classList.add("drag-active");
    });
  });

  ["dragleave", "drop"].forEach(function (evtName) {
    dropZone.addEventListener(evtName, function (event) {
      event.preventDefault();
      event.stopPropagation();
      dropZone.classList.remove("drag-active");
    });
  });

  dropZone.addEventListener("drop", function (event) {
    const dt = event.dataTransfer;
    if (dt && dt.files) {
      addFiles(dt.files);
    }
  });

  // Compression presets & controls
  presetButtons.forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (isConverting) return;
      if (qualitySlider) qualitySlider.value = btn.dataset.quality || "92";
      if (compressToggle) compressToggle.checked = btn.dataset.compress === "true";
      updateQualityUI();
    });
  });

  if (formatSelect) formatSelect.addEventListener("change", updateQualityUI);
  if (qualitySlider) qualitySlider.addEventListener("input", updateQualityUI);
  if (compressToggle) compressToggle.addEventListener("change", updateQualityUI);

  // Clean up object URLs on page unload to prevent memory leaks
  window.addEventListener("pagehide", function () {
    queue.forEach(revokeItemPreview);
  });

  updateQualityUI();
})();
