(function () {
    "use strict";

    // Always enable real photograph preview on resident complaint form
    const photoInput = document.getElementById("res-cmp-photo");
    const photoPreviewWrap = document.getElementById("res-cmp-photo-preview-wrap");
    const photoPreviewImg = document.getElementById("res-cmp-photo-preview");
    if (photoInput && photoPreviewWrap && photoPreviewImg) {
        photoInput.addEventListener("change", function () {
            const file = this.files && this.files[0];
            if (file && /^image\/(jpeg|png)$/i.test(file.type)) {
                const reader = new FileReader();
                reader.onload = function (ev) {
                    photoPreviewImg.src = ev.target.result;
                    photoPreviewWrap.style.display = "block";
                };
                reader.readAsDataURL(file);
            } else {
                photoPreviewImg.src = "";
                photoPreviewWrap.style.display = "none";
            }
        });
    }

    const body = document.body;
    if (!body || body.dataset.userRole !== "resident") {
        return;
    }

    const params = new URLSearchParams(window.location.search);
    if (params.get("tour") !== "1") {
        return;
    }

    const lang = body.dataset.lang === "ta" ? "ta" : "en";
    const speechLang = lang === "ta" ? "ta-IN" : "en-IN";
    let currentStep = Math.max(1, Math.min(6, parseInt(params.get("step") || "1", 10) || 1));
    const submittedCode = params.get("code") || "";
    let practiceMode = false;

    const COPY = {
        en: {
            stepLabel: "Step {n} of 6",
            prev: "Previous",
            next: "Next",
            skip: "Skip",
            exit: "Exit Tour",
            finish: "Finish Tour",
            listen: "Listen",
            replay: "Replay",
            stop: "Stop",
            practiceOn: "Practice Mode: ON (No real complaint saved)",
            practiceOff: "Try Practice Mode",
            practiceBanner: "PRACTICE MODE: Submitting will NOT save any real complaint to the database.",
            practiceDone: "Practice complete! No real complaint was created. You can turn off Practice Mode to submit a real complaint or Finish Tour.",
            voiceUnavailable: "Voice guidance is not available on this device. Please read the instruction above.",
            errDesc: "Please enter a short description of the problem before moving to the next step.",
            errLoc: "Please enter the problem location (or share GPS location) before moving to the next step.",
            steps: {
                1: {
                    title: "Step 1: Report a Problem",
                    text: "Use this Report Problem section whenever you see stagnant greywater, overflow, drainage blockage, or improper disposal. Click Next to start filling out the real form.",
                    selector: "#resident-report-card"
                },
                2: {
                    title: "Step 2: Fill in Complaint Details",
                    text: "Choose the Complaint Category and type a short Problem Description explaining what you observed.",
                    selector: "#res-cmp-desc",
                    extraSelector: "#res-cmp-cat"
                },
                3: {
                    title: "Step 3: Upload a Photograph (Optional)",
                    text: "Tap Choose File to select a real photo of the problem. You will see a preview of your photo right below. Never worry if you do not have a photo—it is optional.",
                    selector: "#res-cmp-photo"
                },
                4: {
                    title: "Step 4: Share Problem Location",
                    text: "Type the landmark or address so the Panchayat can find the spot. You may also tap Share Problem Location to attach GPS (only with your permission).",
                    selector: "#res-cmp-loc",
                    extraSelector: "#share-problem-loc-btn"
                },
                5: {
                    title: "Step 5: Submit Your Complaint",
                    text: "When you are ready, click Submit Sanitation Report. Your complaint will be saved with a real reference number for Panchayat review (or test it safely in Practice Mode).",
                    selector: "#res-cmp-submit-btn"
                },
                6: {
                    title: "Step 6: Track Your Complaint",
                    text: (submittedCode ? "Your complaint " + submittedCode + " is saved! " : "") + "Here on My Complaints you can check real statuses: Pending Verification (Awaiting Panchayat Review), Verified, Inspection Assigned, In Progress, and Resolved.",
                    selector: submittedCode ? "tr[data-complaint-code='" + submittedCode + "']" : "#my-complaints-section",
                    fallbackSelector: "#my-complaints-section"
                }
            }
        },
        ta: {
            stepLabel: "படி {n} / 6",
            prev: "முந்தையது",
            next: "அடுத்தது",
            skip: "தவிர்",
            exit: "வெளியேறு",
            finish: "வழிகாட்டியை முடி",
            listen: "கேளுங்கள்",
            replay: "மீண்டும் கேள்",
            stop: "நிறுத்து",
            practiceOn: "பயிற்சி முறை: இயக்கத்தில் (உண்மைப் புகார் சேமிக்கப்படாது)",
            practiceOff: "பயிற்சி முறையில் முயற்சி செய்",
            practiceBanner: "பயிற்சி முறை: இதில் சமர்ப்பித்தால் உண்மையான புகார் எதுவும் சேமிக்கப்படாது.",
            practiceDone: "பயிற்சி முடிந்தது! எந்த உண்மைப் புகாரும் சேமிக்கப்படவில்லை. உண்மைப் புகார் அனுப்ப பயிற்சி முறையை அணைக்கவும்.",
            voiceUnavailable: "இந்த சாதனத்தில் தமிழ் குரல் வழிகாட்டி கிடைக்கவில்லை. மேலே உள்ள வழிமுறையைப் படிக்கவும்.",
            errDesc: "அடுத்த படிக்கு செல்லும் முன் பிரச்சனை விவரத்தை சுருக்கமாக எழுதவும்.",
            errLoc: "அடுத்த படிக்கு செல்லும் முன் பிரச்சனை இடத்தை எழுதவும் (அல்லது GPS பகிரவும்).",
            steps: {
                1: {
                    title: "படி 1: பிரச்சனையைத் தெரிவி",
                    text: "தேங்கிய கழிவுநீர், கால்வாய் அடைப்பு அல்லது நீர் வழிந்தோடுதல் இருந்தால் இந்தப் பகுதியில் புகார் செய்யலாம். படிவத்தை நிரப்ப 'அடுத்தது' அழுத்தவும்.",
                    selector: "#resident-report-card"
                },
                2: {
                    title: "படி 2: புகார் விவரங்களை நிரப்பு",
                    text: "பிரச்சனை வகையைத் தேர்ந்தெடுத்து, நீங்கள் பார்த்த பிரச்சனையை சுருக்கமாக எழுதுங்கள்.",
                    selector: "#res-cmp-desc",
                    extraSelector: "#res-cmp-cat"
                },
                3: {
                    title: "படி 3: புகைப்படம் இணைக்கவும் (விருப்பம்)",
                    text: "பிரச்சனையின் உண்மையான புகைப்படத்தைத் தேர்ந்தெடுக்கவும். கீழே படத்தின் முன்னோட்டம் தெரியும். புகைப்படம் இல்லையென்றாலும் பரவாயில்லை.",
                    selector: "#res-cmp-photo"
                },
                4: {
                    title: "படி 4: பிரச்சனை இடத்தை பகிரவும்",
                    text: "ஊராட்சி இடத்தை எளிதாகக் கண்டறிய முகவரி அல்லது அடையாளத்தை எழுதுங்கள். விருப்பப்பட்டால் உங்கள் அனுமதியுடன் GPS இடத்தை பகிரலாம்.",
                    selector: "#res-cmp-loc",
                    extraSelector: "#share-problem-loc-btn"
                },
                5: {
                    title: "படி 5: புகாரை சமர்ப்பி",
                    text: "எல்லாம் சரியாக இருந்தால் 'புகார் சமர்ப்பி' பொத்தானை அழுத்தவும். உங்கள் புகார் சேமிக்கப்பட்டு உண்மையான புகார் எண் வழங்கப்படும் (அல்லது பயிற்சி முறையில் சோதிக்கலாம்).",
                    selector: "#res-cmp-submit-btn"
                },
                6: {
                    title: "படி 6: புகார் நிலையைப் பார்",
                    text: (submittedCode ? "உங்கள் புகார் " + submittedCode + " சேமிக்கப்பட்டது! " : "") + "இங்கே 'என் புகார்கள்' பகுதியில் ஊராட்சி சரிபார்ப்பு நிலுவையில், சரிபார்க்கப்பட்டது, பணியாளர் நியமிக்கப்பட்டார், பணி நடைபெறுகிறது, தீர்க்கப்பட்டது ஆகிய நிலைகளைப் பார்க்கலாம்.",
                    selector: submittedCode ? "tr[data-complaint-code='" + submittedCode + "']" : "#my-complaints-section",
                    fallbackSelector: "#my-complaints-section"
                }
            }
        }
    };

    const t = COPY[lang];

    // Create floating/docked guided tour panel
    const panel = document.createElement("aside");
    panel.id = "aquaguard-guided-tour";
    panel.className = "aq-tour-panel";
    panel.setAttribute("aria-live", "polite");
    panel.innerHTML = `
        <div class="aq-tour-header">
            <span class="aq-tour-progress" id="aq-tour-progress"></span>
            <div class="aq-tour-top-actions">
                <button type="button" class="aq-tour-mini-btn" id="aq-tour-practice-btn"></button>
                <button type="button" class="aq-tour-mini-btn" id="aq-tour-skip-btn">${t.skip}</button>
                <button type="button" class="aq-tour-mini-btn" id="aq-tour-exit-btn">${t.exit}</button>
            </div>
        </div>
        <div class="aq-tour-practice-banner" id="aq-tour-practice-banner" style="display:none;">${t.practiceBanner}</div>
        <h4 class="aq-tour-title" id="aq-tour-title"></h4>
        <p class="aq-tour-text" id="aq-tour-text"></p>
        <div class="aq-tour-error" id="aq-tour-error" style="display:none;"></div>
        <div class="aq-tour-voice-row">
            <button type="button" class="aq-tour-voice-btn" id="aq-tour-listen-btn">&#128266; ${t.listen}</button>
            <button type="button" class="aq-tour-voice-btn secondary" id="aq-tour-replay-btn">&#8635; ${t.replay}</button>
            <button type="button" class="aq-tour-voice-btn secondary" id="aq-tour-stop-btn">&#9632; ${t.stop}</button>
        </div>
        <div class="aq-tour-voice-fallback" id="aq-tour-voice-fallback" style="display:none;">${t.voiceUnavailable}</div>
        <div class="aq-tour-nav">
            <button type="button" class="btn btn-secondary" id="aq-tour-prev-btn">${t.prev}</button>
            <button type="button" class="btn btn-primary" id="aq-tour-next-btn">${t.next}</button>
        </div>
    `;
    document.body.appendChild(panel);

    const progressEl = document.getElementById("aq-tour-progress");
    const titleEl = document.getElementById("aq-tour-title");
    const textEl = document.getElementById("aq-tour-text");
    const errorEl = document.getElementById("aq-tour-error");
    const prevBtn = document.getElementById("aq-tour-prev-btn");
    const nextBtn = document.getElementById("aq-tour-next-btn");
    const skipBtn = document.getElementById("aq-tour-skip-btn");
    const exitBtn = document.getElementById("aq-tour-exit-btn");
    const practiceBtn = document.getElementById("aq-tour-practice-btn");
    const practiceBanner = document.getElementById("aq-tour-practice-banner");
    const listenBtn = document.getElementById("aq-tour-listen-btn");
    const replayBtn = document.getElementById("aq-tour-replay-btn");
    const stopBtn = document.getElementById("aq-tour-stop-btn");
    const voiceFallback = document.getElementById("aq-tour-voice-fallback");
    const tourModeInput = document.getElementById("res-tour-mode");
    const complaintForm = document.getElementById("resident-complaint-form");

    if (tourModeInput) {
        tourModeInput.value = "1";
    }

    function stopSpeech() {
        if ("speechSynthesis" in window) {
            window.speechSynthesis.cancel();
        }
    }

    function speakCurrent() {
        voiceFallback.style.display = "none";
        if (!("speechSynthesis" in window)) {
            voiceFallback.style.display = "block";
            return;
        }
        const voices = window.speechSynthesis.getVoices();
        const prefix = speechLang.split("-")[0].toLowerCase();
        const match = voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix));
        if (voices.length > 0 && !match) {
            voiceFallback.style.display = "block";
            return;
        }
        stopSpeech();
        const utter = new SpeechSynthesisUtterance(titleEl.textContent + ". " + textEl.textContent);
        utter.lang = speechLang;
        if (match) utter.voice = match;
        utter.onerror = function () {
            voiceFallback.style.display = "block";
        };
        window.speechSynthesis.speak(utter);
    }

    function clearHighlights() {
        document.querySelectorAll(".aq-tour-highlight").forEach((el) => {
            el.classList.remove("aq-tour-highlight");
        });
    }

    function completeAndExit(redirectToDashboard) {
        stopSpeech();
        clearHighlights();
        fetch("/onboarding/complete", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ lang: lang })
        }).finally(function () {
            panel.remove();
            if (redirectToDashboard && window.location.pathname !== "/dashboard") {
                window.location.href = "/dashboard";
            } else {
                const cleanUrl = window.location.pathname;
                window.history.replaceState({}, "", cleanUrl);
            }
        });
    }

    function updatePracticeUI() {
        practiceBtn.textContent = practiceMode ? t.practiceOn : t.practiceOff;
        practiceBtn.classList.toggle("active", practiceMode);
        practiceBanner.style.display = practiceMode ? "block" : "none";
        if (tourModeInput) {
            tourModeInput.value = practiceMode ? "0" : "1";
        }
    }

    function renderStep(stepNum) {
        stopSpeech();
        clearHighlights();
        errorEl.style.display = "none";
        voiceFallback.style.display = "none";
        currentStep = stepNum;

        const cfg = t.steps[stepNum];
        progressEl.textContent = t.stepLabel.replace("{n}", String(stepNum));
        titleEl.textContent = cfg.title;
        textEl.textContent = cfg.text;

        const target = document.querySelector(cfg.selector) || (cfg.fallbackSelector ? document.querySelector(cfg.fallbackSelector) : null);
        if (target) {
            target.classList.add("aq-tour-highlight");
            target.scrollIntoView({ behavior: "smooth", block: "center" });
        }
        if (cfg.extraSelector) {
            const extra = document.querySelector(cfg.extraSelector);
            if (extra) extra.classList.add("aq-tour-highlight");
        }

        prevBtn.style.display = stepNum > 1 ? "inline-flex" : "none";
        nextBtn.textContent = stepNum === 6 ? t.finish : t.next;
        updatePracticeUI();
    }

    prevBtn.addEventListener("click", function () {
        if (currentStep === 6 && window.location.pathname === "/complaints") {
            window.location.href = "/dashboard?tour=1&step=5";
            return;
        }
        if (currentStep > 1) {
            renderStep(currentStep - 1);
        }
    });

    nextBtn.addEventListener("click", function () {
        errorEl.style.display = "none";
        if (currentStep === 2) {
            const desc = document.getElementById("res-cmp-desc");
            if (desc && !desc.value.trim()) {
                errorEl.textContent = t.errDesc;
                errorEl.style.display = "block";
                desc.focus();
                return;
            }
        }
        if (currentStep === 4) {
            const loc = document.getElementById("res-cmp-loc");
            const lat = document.getElementById("res-lat");
            const hasLoc = (loc && loc.value.trim()) || (lat && lat.value.trim());
            if (!hasLoc) {
                errorEl.textContent = t.errLoc;
                errorEl.style.display = "block";
                if (loc) loc.focus();
                return;
            }
        }
        if (currentStep === 5) {
            // Do not auto-submit; either focus the real Submit button or let user go to My Complaints
            const submitBtn = document.getElementById("res-cmp-submit-btn");
            if (submitBtn) {
                submitBtn.focus();
                submitBtn.scrollIntoView({ behavior: "smooth", block: "center" });
            }
            return;
        }
        if (currentStep === 6) {
            completeAndExit(false);
            return;
        }
        renderStep(currentStep + 1);
    });

    if (complaintForm) {
        complaintForm.addEventListener("submit", function (ev) {
            if (practiceMode) {
                ev.preventDefault();
                errorEl.style.display = "none";
                const desc = document.getElementById("res-cmp-desc");
                const loc = document.getElementById("res-cmp-loc");
                if (desc && !desc.value.trim()) {
                    errorEl.textContent = t.errDesc;
                    errorEl.style.display = "block";
                    return;
                }
                if (loc && !loc.value.trim()) {
                    errorEl.textContent = t.errLoc;
                    errorEl.style.display = "block";
                    return;
                }
                textEl.textContent = t.practiceDone;
            }
        });
    }

    practiceBtn.addEventListener("click", function () {
        practiceMode = !practiceMode;
        updatePracticeUI();
    });
    skipBtn.addEventListener("click", function () {
        completeAndExit(false);
    });
    exitBtn.addEventListener("click", function () {
        completeAndExit(false);
    });
    listenBtn.addEventListener("click", speakCurrent);
    replayBtn.addEventListener("click", speakCurrent);
    stopBtn.addEventListener("click", stopSpeech);

    renderStep(currentStep);
})();
