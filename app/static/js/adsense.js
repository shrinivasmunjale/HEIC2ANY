/**
 * HEIC2ANY — Safe, consent-aware Google AdSense initializer.
 * Only activates when ADSENSE_ENABLED=true and a valid publisher client ID is set.
 */
(function () {
  "use strict";

  const CONSENT_KEY = "heic2any_ad_consent";
  const banner = document.getElementById("consent-banner");
  const acceptBtn = document.getElementById("consent-accept");
  const essentialBtn = document.getElementById("consent-essential");

  function getSavedConsent() {
    try {
      return window.localStorage.getItem(CONSENT_KEY);
    } catch (_err) {
      return null;
    }
  }

  function saveConsent(value) {
    try {
      window.localStorage.setItem(CONSENT_KEY, value);
    } catch (_err) {
      // Ignore storage failures (e.g. private browsing restrictions)
    }
  }

  function initAdSlots(consentChoice) {
    const body = document.body;
    if (!body || body.dataset.adsenseLive !== "true") {
      return;
    }

    window.adsbygoogle = window.adsbygoogle || [];
    // Respect user's choice by requesting non-personalized ads when declined
    if (consentChoice === "essential") {
      window.adsbygoogle.requestNonPersonalizedAds = 1;
    } else {
      window.adsbygoogle.requestNonPersonalizedAds = 0;
    }

    const slots = document.querySelectorAll("ins.adsbygoogle:not([data-adsbygoogle-status])");
    slots.forEach(function () {
      try {
        window.adsbygoogle.push({});
      } catch (_err) {
        // Ad blocker or network restriction — fail silently without breaking converter
      }
    });
  }

  const saved = getSavedConsent();
  if (saved) {
    initAdSlots(saved);
  } else if (banner) {
    if (document.body && document.body.dataset.adsenseLive === "true") {
      banner.hidden = false;
    }
  }

  if (acceptBtn) {
    acceptBtn.addEventListener("click", function () {
      saveConsent("accepted");
      if (banner) banner.hidden = true;
      initAdSlots("accepted");
    });
  }

  if (essentialBtn) {
    essentialBtn.addEventListener("click", function () {
      saveConsent("essential");
      if (banner) banner.hidden = true;
      initAdSlots("essential");
    });
  }
})();
