/**
 * HEIC2ANY — Modular Frontend Controller
 * Handles drag-and-drop uploads, mobile pickers, client-side previews,
 * batch conversion with XHR progress, individual/ZIP downloads,
 * instant file deletion, mobile navigation, and FAQ UX.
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
  const MAX_BATCH_SIZE = Number(rootEl?.dataset.maxBatchSize || 20);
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
  const convertBtn = document.getElementById("convert-btn");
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
  /** @type {Array<{id: string, file: File, previewUrl: string | null, result: object | null}>} */
  let queue = [];
  let activeJobId = null;
  let isConverting = false;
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

  function updateQualityUI() {
    if (!formatSelect || !qualitySlider || !qualityBadge) return;
    const fmt = formatSelect.value.toUpperCase();
    const q = Number(qualitySlider.value);

    if (fmt === "PNG") {
      qualitySlider.disabled = true;
      qualityBadge.textContent = "Lossless PNG";
    } else {
      qualitySlider.disabled = isConverting;
      if (fmt === "WEBP" && q === 100) {
        qualityBadge.textContent = "100% Lossless";
      } else if (q >= 90) {
        qualityBadge.textContent = `${q}% · Best`;
      } else if (q >= 75) {
        qualityBadge.textContent = `${q}% · Balanced`;
      } else {
        qualityBadge.textContent = `${q}% · Smaller`;
      }
    }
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
  // Adding & Removing Files
  // ------------------------------------------------------------------
  function addFiles(fileList) {
    if (isConverting || !fileList || fileList.length === 0) return;
    hideAlert();

    const rejected = [];
    let added = 0;

    Array.from(fileList).forEach(function (file) {
      if (queue.length >= MAX_BATCH_SIZE) {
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
      // Preview locally using object URLs (revoked cleanly when removed/cleared)
      try {
        previewUrl = URL.createObjectURL(file);
      } catch (_err) {
        previewUrl = null;
      }

      queue.push({
        id: `item-${nextUid++}`,
        file: file,
        previewUrl: previewUrl,
        result: null,
      });
      added += 1;
    });

    if (added > 0) {
      // Clear previous job toolbar when user adds fresh files
      activeJobId = null;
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
    if (resultsToolbar) resultsToolbar.hidden = true;
    hideProgress();
    if (resetAlert !== false) hideAlert();
    renderQueue();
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

    fileListEl.innerHTML = "";
    queue.forEach(function (item) {
      const row = document.createElement("div");
      row.className = "file-item";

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
          // Android/Windows Chrome cannot natively render HEIC in <img>; show crisp badge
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

      if (item.result) {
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
      fileListEl.appendChild(row);
    });

    if (convertBtn) {
      convertBtn.disabled = isConverting || queue.length === 0;
    }
    if (addMoreBtn) addMoreBtn.disabled = isConverting;
    if (clearAllBtn) clearAllBtn.disabled = isConverting;
    if (formatSelect) formatSelect.disabled = isConverting;
    updateQualityUI();
  }

  // ------------------------------------------------------------------
  // Batch Conversion via XMLHttpRequest (for accurate upload progress)
  // ------------------------------------------------------------------
  function startConversion() {
    if (isConverting || queue.length === 0) return;

    hideAlert();
    isConverting = true;
    activeJobId = null;
    if (resultsToolbar) resultsToolbar.hidden = true;
    queue.forEach(function (item) { item.result = null; });
    renderQueue();
    setProgress(2, "Preparing images for upload…");

    const formData = new FormData();
    queue.forEach(function (item) {
      formData.append("files", item.file, item.file.name);
    });
    formData.append("output_format", formatSelect ? formatSelect.value : "JPG");
    formData.append("quality", qualitySlider ? qualitySlider.value : "92");

    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/convert", true);
    xhr.responseType = "json";

    xhr.upload.addEventListener("progress", function (event) {
      if (!event.lengthComputable) return;
      const uploadPct = Math.round((event.loaded / event.total) * 70);
      setProgress(
        Math.max(4, uploadPct),
        uploadPct >= 70 ? "Converting images securely…" : `Uploading images (${Math.round((event.loaded / event.total) * 100)}%)…`
      );
    });

    xhr.upload.addEventListener("load", function () {
      setProgress(78, "Converting images securely…");
    });

    xhr.addEventListener("load", function () {
      isConverting = false;
      let data = xhr.response;
      if (typeof data === "string") {
        try { data = JSON.parse(data); } catch (_err) { data = null; }
      }

      if (xhr.status < 200 || xhr.status >= 300 || !data) {
        const msg =
          (data && data.error && data.error.message) ||
          "Conversion failed due to a server error. Please try again.";
        hideProgress();
        showAlert(msg, "error");
        renderQueue();
        return;
      }

      // Attach individual results back to queue items in order
      if (Array.isArray(data.files)) {
        data.files.forEach(function (res, idx) {
          if (queue[idx]) {
            queue[idx].result = res;
          }
        });
      }

      const succeeded = data.summary?.succeeded || 0;
      const failed = data.summary?.failed || 0;
      activeJobId = data.job_id || null;

      setProgress(
        100,
        failed > 0
          ? `Finished: ${succeeded} converted, ${failed} failed.`
          : `All ${succeeded} ${succeeded === 1 ? "image" : "images"} converted!`
      );

      if (succeeded > 0 && resultsToolbar && resultsSummary) {
        resultsToolbar.hidden = false;
        resultsSummary.textContent =
          `${succeeded} converted to ${data.output_format}. Originals deleted immediately; outputs auto-delete in ${data.retention_minutes || RETENTION_MINUTES} min.`;

        if (downloadZipBtn && data.zip_url) {
          downloadZipBtn.href = data.zip_url;
          downloadZipBtn.hidden = succeeded < 2;
        }
        if (deleteNowBtn) {
          deleteNowBtn.hidden = !activeJobId;
          deleteNowBtn.disabled = false;
        }
      }

      if (succeeded === 0) {
        showAlert("None of the uploaded files could be converted. Check individual errors below.", "error");
      }

      renderQueue();
    });

    xhr.addEventListener("error", function () {
      isConverting = false;
      hideProgress();
      showAlert("Network error while uploading. Please check your connection and try again.", "error");
      renderQueue();
    });

    xhr.send(formData);
  }

  function deleteServerFilesNow() {
    if (!activeJobId) return;
    if (deleteNowBtn) deleteNowBtn.disabled = true;

    fetch(`/api/jobs/${encodeURIComponent(activeJobId)}`, { method: "DELETE" })
      .then(function (resp) { return resp.json(); })
      .then(function () {
        activeJobId = null;
        if (resultsToolbar) resultsToolbar.hidden = true;
        queue.forEach(function (item) { item.result = null; });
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

  if (formatSelect) formatSelect.addEventListener("change", updateQualityUI);
  if (qualitySlider) qualitySlider.addEventListener("input", updateQualityUI);

  // Clean up object URLs on page unload to prevent memory leaks
  window.addEventListener("pagehide", function () {
    queue.forEach(revokeItemPreview);
  });

  updateQualityUI();
})();
