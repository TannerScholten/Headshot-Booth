// Party Print Booth Operator HUD Controller

const POLL_INTERVAL_MS = 1000;

let latestState = null;
let currentKeeperId = null;
let currentKeeperMode = null; // "pending" | "recent" | null
let selectedPendingJobId = null;
let lastSeenMaxPendingId = 0;
let lastAutoPickedMaxPendingId = 0;
let pollInFlight = false;
let consecutivePollErrors = 0;
let chimeEnabled = localStorage.getItem("ppbChimeEnabled") !== "false";
let burstUploadOthers = localStorage.getItem("ppbBurstUploadOthers") !== "false";
let standbyShowQr = localStorage.getItem("ppbStandbyQrEnabled") !== "false";
let queueFilter = localStorage.getItem("ppbQueueFilter") || "all";
let sharedAudioCtx = null;
let labelDirtyForJobId = null;

// DOM References
const connDot = document.getElementById("conn-dot");
const printerStatusPill = document.getElementById("printer-status-pill");
const queueEtaPill = document.getElementById("queue-eta-pill");
const batteryWarningPill = document.getElementById("battery-warning-pill");
const trayCard = document.getElementById("tray-card");
const trayCountEl = document.getElementById("tray-count");
const ribbonCard = document.getElementById("ribbon-card");
const ribbonCountEl = document.getElementById("ribbon-count");
const totalPrintedEl = document.getElementById("total-printed");
const btnPauseResume = document.getElementById("btn-pause-resume");
const zfUploadedEl = document.getElementById("zf-uploaded");
const zfPendingEl = document.getElementById("zf-pending");
const zfFailedEl = document.getElementById("zf-failed");
const zfOfflineNote = document.getElementById("zf-offline-note");
const btnZfToggle = document.getElementById("btn-zf-toggle");
const btnZfRetry = document.getElementById("btn-zf-retry");
const btnChime = document.getElementById("btn-chime");

const offlineBanner = document.getElementById("offline-banner");
const pauseBanner = document.getElementById("pause-banner");
const pauseBannerIcon = document.getElementById("pause-banner-icon");
const pauseBannerTitle = document.getElementById("pause-banner-title");
const pauseBannerSub = document.getElementById("pause-banner-sub");
const pauseBannerActions = document.getElementById("pause-banner-actions");

const keeperJobBadge = document.getElementById("keeper-job-badge");
const keeperOrientBadge = document.getElementById("keeper-orient-badge");
const keeperWaitingBadge = document.getElementById("keeper-waiting-badge");
const keeperStatusNote = document.getElementById("keeper-status-note");
const btnOpenLightbox = document.getElementById("btn-open-lightbox");
const pendingFilmstrip = document.getElementById("pending-filmstrip");
const burstBar = document.getElementById("burst-bar");
const chkBurstDigital = document.getElementById("chk-burst-digital");
const burstCheckboxText = document.getElementById("burst-checkbox-text");
const allDigitalCount = document.getElementById("all-digital-count");

const keeperEmpty = document.getElementById("keeper-empty");
const keeperPreviewImg = document.getElementById("keeper-preview-img");
const keeperLabelInput = document.getElementById("keeper-label-input");
const btnSaveLabel = document.getElementById("btn-save-label");
const copiesGrid = document.getElementById("copies-grid");
const btnDigitalOnly = document.getElementById("btn-digital-only");
const btnDiscardKeeper = document.getElementById("btn-discard-keeper");
const btnReprintLatest = document.getElementById("btn-reprint-latest");

const queueSummaryEl = document.getElementById("queue-summary");
const queueListEl = document.getElementById("queue-list");

const roamingOverlay = document.getElementById("roaming-overlay");
const roamingMain = document.getElementById("roaming-main");
const roamingQrPanel = document.getElementById("roaming-qr-panel");
const roamingSubtitleText = document.getElementById("roaming-subtitle-text");
const btnStandbyQrToggle = document.getElementById("btn-standby-qr-toggle");
const roamingEventTitle = document.getElementById("roaming-event-title");
const roamingPrintEta = document.getElementById("roaming-print-eta");
const roamingIngestStat = document.getElementById("roaming-ingest-stat");
const roamingGalleryUrl = document.getElementById("roaming-gallery-url");

const qrModal = document.getElementById("qr-modal");
const modalQrUrl = document.getElementById("modal-qr-url");

const lightboxModal = document.getElementById("lightbox-modal");
const lbJobBadge = document.getElementById("lb-job-badge");
const lbOrientBadge = document.getElementById("lb-orient-badge");
const lbWaitingBadge = document.getElementById("lb-waiting-badge");
const lbLabelText = document.getElementById("lb-label-text");
const lbPreviewImg = document.getElementById("lb-preview-img");
const lbPrevBtn = document.getElementById("lb-prev-btn");
const lbNextBtn = document.getElementById("lb-next-btn");
const lbFooterPending = document.getElementById("lb-footer-pending");

document.addEventListener("DOMContentLoaded", () => {
    updateChimeButton();
    setupBurstCheckbox();
    updateStandbyQrUI();
    updateQueueFilterUI();
    setupKeyboardShortcuts();
    setupLabelInput();
    pollState();
    setInterval(pollState, POLL_INTERVAL_MS);
});

function setupBurstCheckbox() {
    if (!chkBurstDigital) return;
    chkBurstDigital.checked = burstUploadOthers;
    chkBurstDigital.addEventListener("change", () => {
        burstUploadOthers = chkBurstDigital.checked;
        localStorage.setItem("ppbBurstUploadOthers", burstUploadOthers);
    });
}

function isTypingElement(el) {
    if (!el) return false;
    const tag = el.tagName;
    return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

function isVisible(el) {
    return Boolean(el && !el.classList.contains("hidden"));
}

function setupKeyboardShortcuts() {
    document.addEventListener("keydown", (e) => {
        if (e.ctrlKey || e.metaKey || e.altKey) return;

        const consModal = document.getElementById("consumables-modal");
        if (isVisible(consModal)) {
            if (e.key === "Escape") {
                e.preventDefault();
                closeConsumablesModal();
            }
            return;
        }

        if (isVisible(qrModal)) {
            if (e.key === "Escape" || e.key === "q" || e.key === "Q") {
                e.preventDefault();
                closeQrModal();
            }
            return;
        }

        if (isVisible(roamingOverlay)) {
            if (e.key === "Escape") {
                e.preventDefault();
                closeRoamingOverlay();
            }
            return;
        }

        if (isTypingElement(e.target) || isTypingElement(document.activeElement)) {
            if (e.key === "Escape") {
                document.activeElement.blur();
            }
            return;
        }

        // Lightbox-specific controls
        if (isVisible(lightboxModal)) {
            if (e.key === "Escape" || e.key === " ") {
                e.preventDefault();
                closeLightbox();
                return;
            }
            if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
                e.preventDefault();
                stepPendingSelection(e.key === "ArrowRight" ? 1 : -1);
                return;
            }
            if (e.key >= "1" && e.key <= "6" && currentKeeperId && currentKeeperMode === "pending") {
                e.preventDefault();
                confirmSelectedKeeper(parseInt(e.key, 10));
                return;
            }
            if (e.key === "0" && currentKeeperId && currentKeeperMode === "pending") {
                e.preventDefault();
                confirmSelectedKeeper(0);
                return;
            }
            return;
        }

        // Main HUD hotkeys
        if (e.key === " ") {
            if (currentKeeperId) {
                e.preventDefault();
                openLightbox();
            }
            return;
        }

        if (e.key === "r" || e.key === "R") {
            e.preventDefault();
            openRoamingOverlay();
            return;
        }

        if (e.key === "q" || e.key === "Q") {
            e.preventDefault();
            openQrModal();
            return;
        }

        if (e.key === "x" || e.key === "X" || e.key === "Delete") {
            if (currentKeeperId && currentKeeperMode === "pending") {
                e.preventDefault();
                discardKeeper();
            }
            return;
        }

        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
            const pendingJobs = latestState?.pending_copies_jobs || [];
            if (pendingJobs.length > 1) {
                e.preventDefault();
                stepPendingSelection(e.key === "ArrowRight" ? 1 : -1);
            }
            return;
        }

        if (e.key === "a" || e.key === "A") {
            const pendingJobs = latestState?.pending_copies_jobs || [];
            if (pendingJobs.length > 1) {
                e.preventDefault();
                confirmAllPendingDigital();
            }
            return;
        }

        if (e.key >= "1" && e.key <= "6") {
            if (currentKeeperId && currentKeeperMode === "pending") {
                e.preventDefault();
                confirmSelectedKeeper(parseInt(e.key, 10));
            }
            return;
        }

        if (e.key === "0") {
            if (currentKeeperId && currentKeeperMode === "pending") {
                e.preventDefault();
                confirmSelectedKeeper(0);
            }
        }
    });
}

function setupLabelInput() {
    keeperLabelInput.addEventListener("input", () => {
        if (currentKeeperId) {
            labelDirtyForJobId = currentKeeperId;
        }
    });
    keeperLabelInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
            e.preventDefault();
            saveCurrentLabel();
            keeperLabelInput.blur();
        }
    });
}

// --- Audio Cue (Single Reused AudioContext) ---
function toggleChime() {
    chimeEnabled = !chimeEnabled;
    localStorage.setItem("ppbChimeEnabled", chimeEnabled);
    updateChimeButton();
    if (chimeEnabled) playChime();
}

function updateChimeButton() {
    if (btnChime) {
        btnChime.textContent = chimeEnabled ? "🔔" : "🔕";
        btnChime.title = chimeEnabled ? "Chime ON (click to mute)" : "Chime OFF (click to enable)";
    }
}

function playChime() {
    if (!chimeEnabled) return;
    try {
        if (!sharedAudioCtx) {
            const Ctx = window.AudioContext || window.webkitAudioContext;
            if (!Ctx) return;
            sharedAudioCtx = new Ctx();
        }
        if (sharedAudioCtx.state === "suspended") {
            sharedAudioCtx.resume().catch(() => {});
        }
        const now = sharedAudioCtx.currentTime;
        const osc = sharedAudioCtx.createOscillator();
        const gain = sharedAudioCtx.createGain();
        osc.type = "sine";
        osc.frequency.setValueAtTime(659.25, now);
        osc.frequency.setValueAtTime(880.0, now + 0.08);
        gain.gain.setValueAtTime(0.14, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + 0.32);
        osc.connect(gain);
        gain.connect(sharedAudioCtx.destination);
        osc.start(now);
        osc.stop(now + 0.34);
    } catch (_) {}
}

function toggleFullscreen() {
    if (!document.fullscreenElement) {
        document.documentElement.requestFullscreen().catch(() => {});
    } else if (document.exitFullscreen) {
        document.exitFullscreen();
    }
}

// --- 1-Second State Polling (In-Flight Guarded) ---
async function pollState() {
    if (pollInFlight) return;
    pollInFlight = true;
    try {
        const resp = await fetch("/api/state", { cache: "no-store" });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const state = await resp.json();
        consecutivePollErrors = 0;
        offlineBanner.classList.add("hidden");
        connDot.classList.add("online");
        connDot.classList.remove("offline");
        latestState = state;
        renderState(state);
    } catch (err) {
        consecutivePollErrors += 1;
        if (consecutivePollErrors >= 2) {
            offlineBanner.classList.remove("hidden");
            connDot.classList.remove("online");
            connDot.classList.add("offline");
        }
    } finally {
        pollInFlight = false;
    }
}

function renderState(state) {
    renderTopBar(state);
    renderPauseBanner(state);
    renderLatestKeeper(state);
    renderQueueList(state);
    renderRoamingAndModals(state);
}

function formatEta(seconds) {
    const s = Math.max(0, Math.round(seconds || 0));
    if (s === 0) return "ETA: Idle";
    const mins = Math.floor(s / 60);
    const rem = s % 60;
    if (mins === 0) return `ETA: ${rem}s`;
    return `ETA: ${mins}m ${String(rem).padStart(2, "0")}s`;
}

function renderTopBar(state) {
    const booth = state.booth_state || {};
    const printer = state.printer || {};
    const power = state.power || {};
    const zf = state.zenfolio_summary || {};
    const counts = zf.counts || {};

    printerStatusPill.className = "status-pill";
    const pState = (printer.state || printer.status || "idle").toLowerCase();
    if (booth.queue_paused) {
        printerStatusPill.classList.add("paused");
        printerStatusPill.textContent = printer.dry_run ? "PAUSED (DRY RUN)" : "PAUSED";
    } else if (pState === "printing") {
        printerStatusPill.classList.add("printing");
        printerStatusPill.textContent = printer.dry_run ? "PRINTING (DRY RUN)" : "PRINTING";
    } else if (pState === "error" || pState === "offline") {
        printerStatusPill.classList.add("error");
        printerStatusPill.textContent = pState.toUpperCase();
    } else if (printer.dry_run || pState === "dry_run") {
        printerStatusPill.classList.add("dry-run");
        printerStatusPill.textContent = "READY (DRY RUN)";
    } else {
        printerStatusPill.textContent = "PRINTER READY";
    }

    queueEtaPill.textContent = formatEta(state.queue_eta_seconds);

    if (power.on_battery) {
        const pct = power.battery_percent !== null && power.battery_percent !== undefined
            ? ` (${power.battery_percent}%)`
            : "";
        batteryWarningPill.textContent = `🔋 ON BATTERY${pct} — CHECK AC`;
        batteryWarningPill.classList.remove("hidden");
    } else {
        batteryWarningPill.classList.add("hidden");
    }

    const trayCap = printer.tray_capacity || 18;
    const ribbonCap = printer.ribbon_capacity || 54;
    const trayRem = booth.tray_remaining ?? 0;
    const ribbonRem = booth.ribbon_remaining ?? 0;

    trayCountEl.textContent = `${trayRem}/${trayCap}`;
    trayCard.classList.toggle("empty", trayRem <= 0);
    trayCard.classList.toggle("low", trayRem > 0 && trayRem <= 3);

    ribbonCountEl.textContent = `${ribbonRem}/${ribbonCap}`;
    ribbonCard.classList.toggle("empty", ribbonRem <= 0);
    ribbonCard.classList.toggle("low", ribbonRem > 0 && ribbonRem <= 6);

    totalPrintedEl.textContent = String(booth.total_prints_tonight ?? 0);

    if (booth.queue_paused) {
        btnPauseResume.className = "btn btn-lg btn-success";
        btnPauseResume.textContent = "▶ Resume Queue";
    } else {
        btnPauseResume.className = "btn btn-lg btn-warning";
        btnPauseResume.textContent = "⏸ Pause Queue";
    }

    const uploaded = counts.uploaded || 0;
    const pending = (counts.pending || 0) + (counts.uploading || 0);
    const failed = counts.failed || 0;
    zfUploadedEl.textContent = `${uploaded} Synced`;
    zfPendingEl.textContent = `${pending} Pending`;
    zfFailedEl.textContent = `${failed} Failed`;
    zfFailedEl.classList.toggle("hidden", failed === 0);
    btnZfRetry.classList.toggle("hidden", failed === 0);

    const zfEnabled = Boolean(booth.zenfolio_enabled);
    const showOfflineNote = zfEnabled && (zf.state === "offline_backoff" || zf.online === false);
    zfOfflineNote.classList.toggle("hidden", !showOfflineNote);

    if (!zfEnabled) {
        btnZfToggle.textContent = "☁ Sync: OFF";
        btnZfToggle.className = "btn btn-md btn-secondary";
    } else if (zf.state === "offline_backoff") {
        btnZfToggle.textContent = "☁ Sync: OFFLINE";
        btnZfToggle.className = "btn btn-md btn-warning";
    } else if (zf.state === "auth_error" || zf.state === "not_configured") {
        btnZfToggle.textContent = "☁ Sync: AUTH";
        btnZfToggle.className = "btn btn-md btn-danger";
    } else {
        btnZfToggle.textContent = "☁ Sync: ON";
        btnZfToggle.className = "btn btn-md btn-success";
    }
}

function renderPauseBanner(state) {
    const booth = state.booth_state || {};
    const printer = state.printer || {};
    const overlays = state.overlays || {};
    const overlayWarnings = overlays.warnings || [];
    const reason = booth.pause_reason || "";
    const trayEmpty = (booth.tray_remaining ?? 0) <= 0 || reason === "tray_empty" || reason === "tray_and_ribbon_empty";
    const ribbonEmpty = (booth.ribbon_remaining ?? 0) <= 0 || reason === "ribbon_empty" || reason === "tray_and_ribbon_empty";

    if (!booth.queue_paused && !trayEmpty && !ribbonEmpty) {
        if (printer.borderless_warning) {
            pauseBanner.classList.remove("hidden", "alert-critical");
            pauseBannerIcon.textContent = "⚠️";
            pauseBannerTitle.textContent = "WINDOWS BORDERLESS SETTING WARNING";
            pauseBannerSub.textContent = printer.borderless_warning;
            pauseBannerActions.innerHTML = "";
        } else if (overlayWarnings.length > 0) {
            pauseBanner.classList.remove("hidden", "alert-critical");
            pauseBannerIcon.textContent = "🖼️";
            pauseBannerTitle.textContent = "OVERLAY CONFIGURATION NOTICE";
            pauseBannerSub.textContent = overlayWarnings.join(" | ");
            pauseBannerActions.innerHTML = "";
        } else {
            pauseBanner.classList.add("hidden");
        }
        return;
    }

    pauseBanner.classList.remove("hidden");
    pauseBannerActions.innerHTML = "";

    if (trayEmpty || ribbonEmpty) {
        pauseBanner.classList.add("alert-critical");
        pauseBannerIcon.textContent = "🛑";
        if (trayEmpty && ribbonEmpty) {
            pauseBannerTitle.textContent = "RELOAD PAPER TRAY & SWAP INK RIBBON";
            pauseBannerSub.textContent = "Both paper tray and ink ribbon are at 0. Replace both to auto-resume printing.";
        } else if (trayEmpty) {
            pauseBannerTitle.textContent = "RELOAD PAPER TRAY";
            pauseBannerSub.textContent = "Paper tray hit 0/18. Insert fresh 18-sheet RP-108 cassette, then click Reloaded.";
        } else {
            pauseBannerTitle.textContent = "SWAP INK RIBBON";
            pauseBannerSub.textContent = "Ink ribbon hit 0/54. Install new RP-108 ink cassette, then click Swapped.";
        }
        if (trayEmpty) {
            const btn = document.createElement("button");
            btn.className = "btn btn-lg btn-success";
            btn.textContent = `📄 Reloaded Tray (+${printer.tray_capacity || 18})`;
            btn.onclick = reloadTray;
            pauseBannerActions.appendChild(btn);
        }
        if (ribbonEmpty) {
            const btn = document.createElement("button");
            btn.className = "btn btn-lg btn-success";
            btn.textContent = `🎞 Swapped Ribbon (+${printer.ribbon_capacity || 54})`;
            btn.onclick = swapRibbon;
            pauseBannerActions.appendChild(btn);
        }
    } else if (reason === "crash_recovery") {
        pauseBanner.classList.add("alert-critical");
        pauseBannerIcon.textContent = "🔁";
        pauseBannerTitle.textContent = "PREVIOUS SESSION INTERRUPTED MID-PRINT";
        pauseBannerSub.textContent = "Verify paper tray / ejected sheet on Canon SELPHY CP1500, then click Resume Queue.";
        const btn = document.createElement("button");
        btn.className = "btn btn-lg btn-success";
        btn.textContent = "▶ Resume Queue";
        btn.onclick = resumeQueue;
        pauseBannerActions.appendChild(btn);
    } else if (reason === "printer_error") {
        pauseBanner.classList.add("alert-critical");
        pauseBannerIcon.textContent = "⚠️";
        pauseBannerTitle.textContent = "PRINTER ERROR — QUEUE PAUSED";
        pauseBannerSub.textContent = printer.last_error || "Check Canon SELPHY CP1500 USB-C cable, power, or paper jam.";
        const btn = document.createElement("button");
        btn.className = "btn btn-lg btn-success";
        btn.textContent = "▶ Resume Printing";
        btn.onclick = resumeQueue;
        pauseBannerActions.appendChild(btn);
    } else {
        pauseBanner.classList.remove("alert-critical");
        pauseBannerIcon.textContent = "⏸";
        pauseBannerTitle.textContent = "PRINT QUEUE PAUSED";
        pauseBannerSub.textContent = "New jobs can still be queued; printing will start when you resume.";
        const btn = document.createElement("button");
        btn.className = "btn btn-lg btn-success";
        btn.textContent = "▶ Resume Queue";
        btn.onclick = resumeQueue;
        pauseBannerActions.appendChild(btn);
    }
}

function selectPendingKeeper(jobId) {
    selectedPendingJobId = jobId;
    if (latestState) {
        renderLatestKeeper(latestState);
        renderRoamingAndModals(latestState);
    }
}

function stepPendingSelection(delta) {
    const pendingJobs = latestState?.pending_copies_jobs || [];
    if (pendingJobs.length <= 1) return;
    const idx = pendingJobs.findIndex((j) => j.id === selectedPendingJobId);
    const cur = idx >= 0 ? idx : 0;
    const next = (cur + delta + pendingJobs.length) % pendingJobs.length;
    selectPendingKeeper(pendingJobs[next].id);
}

function renderPendingFilmstrip(pendingJobs) {
    if (!pendingJobs || pendingJobs.length === 0) {
        pendingFilmstrip.classList.add("hidden");
        pendingFilmstrip.classList.remove("multi-burst");
        burstBar.classList.add("hidden");
        return;
    }

    pendingFilmstrip.classList.remove("hidden");
    pendingFilmstrip.classList.toggle("multi-burst", pendingJobs.length > 1);

    pendingFilmstrip.innerHTML = pendingJobs.map((job) => {
        const isSel = job.id === selectedPendingJobId;
        const jobNum = `#${String(job.job_number).padStart(4, "0")}`;
        const ori = job.orientation === "portrait" ? "V" : "H";
        const rating = Number(job.rating || 0);
        const starHtml = rating > 0
            ? `<span class="filmstrip-star" title="Starred in Lightroom (${rating}★)">★</span>`
            : "";
        const thumbSrc = `/api/jobs/${job.id}/preview?type=framed&v=${encodeURIComponent(job.updated_at || job.id)}`;
        return `
            <button
                type="button"
                class="filmstrip-tile ${isSel ? "selected" : ""}"
                onclick="selectPendingKeeper(${job.id})"
                title="Select ${jobNum} (${job.orientation}${rating > 0 ? `, ${rating}★` : ""}) to print"
            >
                <img src="${thumbSrc}" alt="${jobNum}">
                ${starHtml}
                <span class="filmstrip-badge"><span>${jobNum}</span><span>${ori}</span></span>
            </button>
        `;
    }).join("");

    if (pendingJobs.length > 1) {
        const othersCount = pendingJobs.length - 1;
        burstBar.classList.remove("hidden");
        burstCheckboxText.textContent = `Also upload other ${othersCount} waiting keeper${othersCount > 1 ? "s" : ""} to Zenfolio (0 prints)`;
        allDigitalCount.textContent = String(pendingJobs.length);
    } else {
        burstBar.classList.add("hidden");
    }
}

function renderLatestKeeper(state) {
    const pendingJobs = state.pending_copies_jobs || [];
    const allJobs = state.jobs || [];

    const maxPendingId = pendingJobs.reduce((acc, j) => Math.max(acc, j.id), 0);
    if (maxPendingId > lastSeenMaxPendingId) {
        if (lastSeenMaxPendingId > 0 || pendingJobs.length > 0) {
            playChime();
        }
        lastSeenMaxPendingId = maxPendingId;
    }

    let targetJob = null;
    let mode = null;

    if (pendingJobs.length > 0) {
        const selectionMissing = !pendingJobs.some((j) => j.id === selectedPendingJobId);
        const newArrival = maxPendingId > lastAutoPickedMaxPendingId;
        if (newArrival || selectionMissing) {
            lastAutoPickedMaxPendingId = Math.max(lastAutoPickedMaxPendingId, maxPendingId);
            let best = pendingJobs[0];
            for (const j of pendingJobs) {
                if ((j.rating || 0) > (best.rating || 0)) {
                    best = j;
                }
            }
            targetJob = best;
            selectedPendingJobId = targetJob.id;
        } else {
            targetJob = pendingJobs.find((j) => j.id === selectedPendingJobId) || pendingJobs[0];
        }
        mode = "pending";
    } else {
        selectedPendingJobId = null;
        if (allJobs.length > 0) {
            targetJob = allJobs[0];
            mode = "recent";
        }
    }

    renderPendingFilmstrip(pendingJobs);

    if (!targetJob) {
        currentKeeperId = null;
        currentKeeperMode = null;
        keeperJobBadge.classList.add("hidden");
        keeperOrientBadge.classList.add("hidden");
        keeperWaitingBadge.classList.add("hidden");
        btnOpenLightbox.classList.add("hidden");
        keeperStatusNote.textContent = "Waiting for export...";
        keeperEmpty.classList.remove("hidden");
        keeperPreviewImg.classList.add("hidden");
        setPendingControlsEnabled(false, null);
        return;
    }

    const jobChanged = currentKeeperId !== targetJob.id;
    currentKeeperId = targetJob.id;
    currentKeeperMode = mode;

    keeperEmpty.classList.add("hidden");
    keeperPreviewImg.classList.remove("hidden");
    btnOpenLightbox.classList.remove("hidden");
    const desiredSrc = `/api/jobs/${targetJob.id}/preview?type=framed&v=${encodeURIComponent(targetJob.updated_at || targetJob.id)}`;
    if (keeperPreviewImg.dataset.jobSrc !== desiredSrc) {
        keeperPreviewImg.dataset.jobSrc = desiredSrc;
        keeperPreviewImg.src = desiredSrc;
    }

    keeperJobBadge.classList.remove("hidden");
    keeperJobBadge.textContent = `#${String(targetJob.job_number).padStart(4, "0")}`;

    keeperOrientBadge.classList.remove("hidden");
    keeperOrientBadge.textContent = targetJob.orientation === "portrait" ? "2:3 PORTRAIT" : "3:2 LANDSCAPE";

    if (pendingJobs.length > 1) {
        const idx = pendingJobs.findIndex((j) => j.id === targetJob.id) + 1;
        keeperWaitingBadge.classList.remove("hidden");
        keeperWaitingBadge.textContent = `${idx} of ${pendingJobs.length} waiting`;
    } else {
        keeperWaitingBadge.classList.add("hidden");
    }

    if (mode === "pending") {
        keeperStatusNote.textContent = pendingJobs.length > 1
            ? "Pick photo (←/→ or Space) then 1-6"
            : "Tap 1-6 (or Space to expand)";
        keeperStatusNote.style.color = "#fcd34d";
    } else {
        keeperStatusNote.textContent = formatPrintStatusLabel(targetJob);
        keeperStatusNote.style.color = "#10d1b7";
    }

    if (jobChanged || (document.activeElement !== keeperLabelInput && labelDirtyForJobId !== targetJob.id)) {
        keeperLabelInput.value = targetJob.label || "";
        if (jobChanged) labelDirtyForJobId = null;
    }

    setPendingControlsEnabled(mode === "pending", targetJob);
}

function setPendingControlsEnabled(isPending, job) {
    const copyBtns = copiesGrid.querySelectorAll(".btn-copy");
    copyBtns.forEach((btn) => {
        btn.disabled = !isPending;
    });
    btnDigitalOnly.disabled = !isPending;
    btnDiscardKeeper.disabled = !isPending;
    keeperLabelInput.disabled = !job;
    btnSaveLabel.disabled = !job;

    if (!job || isPending) {
        btnDigitalOnly.classList.remove("hidden");
        btnDiscardKeeper.classList.remove("hidden");
        btnReprintLatest.classList.add("hidden");
    } else {
        btnDigitalOnly.classList.add("hidden");
        btnDiscardKeeper.classList.add("hidden");
        btnReprintLatest.classList.remove("hidden");
    }
}

function formatPrintStatusLabel(job) {
    const st = job.print_status;
    if (st === "pending_copies") return "Awaiting print count";
    if (st === "printing") return `Printing ${Math.min(job.copies_printed + 1, job.copies_requested)} of ${job.copies_requested}`;
    if (st === "queued") return `Queued (${job.copies_printed}/${job.copies_requested})`;
    if (st === "paused") return `Paused (${job.copies_printed}/${job.copies_requested})`;
    if (st === "completed") {
        if (job.job_mode === "roaming") return "Roaming Candid (Unframed)";
        return job.copies_requested === 0
            ? "Digital Only (0 prints)"
            : `Printed ${job.copies_printed}/${job.copies_requested}`;
    }
    if (st === "cancelled") return `Cancelled (${job.copies_printed} printed)`;
    if (st === "failed") return `Failed (${job.copies_printed}/${job.copies_requested})`;
    return st;
}

// --- Right Panel Queue Filter ---
function setQueueFilter(filter) {
    queueFilter = filter;
    localStorage.setItem("ppbQueueFilter", filter);
    updateQueueFilterUI();
    if (latestState) renderQueueList(latestState);
}

function updateQueueFilterUI() {
    ["all", "print", "digital"].forEach((key) => {
        const el = document.getElementById(`qfilter-${key}`);
        if (el) el.classList.toggle("active", queueFilter === key);
    });
}

function renderQueueList(state) {
    const allJobs = state.jobs || [];
    const activeCount = allJobs.filter((j) => ["pending_copies", "queued", "printing", "paused"].includes(j.print_status)).length;

    const filtered = allJobs.filter((job) => {
        if (queueFilter === "print") {
            return job.copies_requested > 0 || ["pending_copies", "queued", "printing", "paused"].includes(job.print_status);
        }
        if (queueFilter === "digital") {
            return (job.copies_requested === 0 && job.print_status === "completed") || job.job_mode === "roaming";
        }
        return true;
    });

    queueSummaryEl.textContent = `${activeCount} active • ${filtered.length} shown`;

    if (filtered.length === 0) {
        queueListEl.innerHTML = `<div class="queue-empty">No matching jobs in this view.</div>`;
        return;
    }

    queueListEl.innerHTML = filtered.map((job) => {
        const jobNum = `#${String(job.job_number).padStart(4, "0")}`;
        const displayTitle = job.label ? `${jobNum} — ${escapeHtml(job.label)}` : `${jobNum} — ${escapeHtml(job.filename)}`;
        const thumbUrl = `/api/jobs/${job.id}/preview?type=framed&v=${encodeURIComponent(job.updated_at || job.id)}`;

        let cardClass = "queue-card";
        if (job.print_status === "printing") cardClass += " is-printing";
        else if (job.print_status === "pending_copies") cardClass += " is-pending-copies";
        else if (job.print_status === "failed") cardClass += " is-failed";

        let pBadgeClass = "q-completed";
        if (job.print_status === "printing") pBadgeClass = "q-printing";
        else if (job.print_status === "queued") pBadgeClass = "q-queued";
        else if (job.print_status === "paused" || job.print_status === "pending_copies") pBadgeClass = "q-paused";
        else if (job.print_status === "failed") pBadgeClass = "q-failed";
        else if (job.print_status === "cancelled") pBadgeClass = "q-cancelled";

        const zfPrefix = state.zenfolio_summary?.upload_filename_prefix || "Plaid_Holiday_Party";
        const hasUploadNum = job.upload_number !== null && job.upload_number !== undefined;
        const seqStr = hasUploadNum ? String(job.upload_number).padStart(3, "0") : null;
        const seqTag = seqStr ? `#${seqStr} ` : "";
        const zfStatus = job.zenfolio_status || "skipped";
        const zfLabelMap = {
            uploaded: `☁ ${seqTag}Synced`,
            uploading: `☁ ${seqTag}Uploading...`,
            pending: `☁ ${seqTag}Queued`,
            failed: `☁ ${seqTag}Sync Failed`,
            skipped: job.print_status === "pending_copies" ? "Awaiting Confirm" : "Skipped",
        };
        const zfText = zfLabelMap[zfStatus] || zfStatus;
        const remoteName = seqStr && zfStatus !== "skipped" ? `${zfPrefix}_${seqStr}.jpg` : "";
        const zfTooltip = [remoteName, job.zenfolio_error || ""].filter(Boolean).join(" — ");

        const pct = job.copies_requested > 0
            ? Math.min(100, Math.round((job.copies_printed / job.copies_requested) * 100))
            : 100;

        const showProgress = job.copies_requested > 0 && ["printing", "queued", "paused"].includes(job.print_status);
        const canCancel = ["pending_copies", "queued", "printing", "paused"].includes(job.print_status);
        const canReprint = job.print_status !== "pending_copies";

        return `
            <div class="${cardClass}">
                <div class="queue-thumb-box" onclick="${job.print_status === "pending_copies" ? `selectPendingKeeper(${job.id})` : `previewJobInToast(${job.job_number})`}">
                    <img class="queue-thumb" src="${thumbUrl}" alt="${jobNum}" loading="lazy">
                </div>
                <div class="queue-card-body">
                    <div class="queue-card-top">
                        <div class="queue-card-title" title="${escapeHtml(job.filename)}">${displayTitle}</div>
                        <div class="queue-card-time">${formatShortTime(job.created_at)}</div>
                    </div>
                    <div class="queue-badges">
                        ${job.job_mode === "roaming" ? `<span class="mode-chip mode-chip-roaming">ROAMING</span>` : ""}
                        <span class="q-badge ${pBadgeClass}">${escapeHtml(formatPrintStatusLabel(job))}</span>
                        <span class="zf-badge zf-badge-${escapeHtml(zfStatus)}" title="${escapeHtml(zfTooltip)}">${escapeHtml(zfText)}</span>
                    </div>
                    ${showProgress ? `
                        <div class="queue-progress-track">
                            <div class="queue-progress-fill" style="width: ${pct}%"></div>
                        </div>` : ""}
                </div>
                <div class="queue-card-actions">
                    ${canReprint ? `<button class="btn btn-sm btn-primary" onclick="reprintJob(${job.id})">+1 Copy</button>` : ""}
                    ${canCancel ? `<button class="btn btn-sm btn-danger" onclick="cancelJob(${job.id})">Cancel</button>` : ""}
                </div>
            </div>
        `;
    }).join("");
}

// --- Roaming Overlay, QR Modal & Guest Pose-Picker Lightbox ---
function renderRoamingAndModals(state) {
    const zf = state.zenfolio_summary || {};
    const publicUrl = zf.public_gallery_url || zf.gallery_url || "https://www.tannerscholten.com/p143105713";
    if (roamingGalleryUrl) roamingGalleryUrl.textContent = publicUrl;
    if (modalQrUrl) modalQrUrl.textContent = publicUrl;
    if (roamingEventTitle && state.event_name) {
        if (/plaid\s+holiday\s+party/i.test(state.event_name)) {
            roamingEventTitle.innerHTML = '<span class="serif-roman">Plaid</span> <span class="serif-italic">Holiday Party</span>';
        } else {
            roamingEventTitle.textContent = state.event_name;
        }
    }

    const rem = state.remaining_copies || 0;
    const eta = Math.max(0, Math.round(state.queue_eta_seconds || 0));
    if (roamingPrintEta) {
        if (rem > 0) {
            roamingPrintEta.textContent = `Printing in progress: ${rem} copy${rem > 1 ? "s" : ""} remaining (${formatEta(eta)})`;
        } else {
            roamingPrintEta.textContent = "SELPHY Print Station Ready";
        }
    }
    const pendingCount = (state.pending_copies_jobs || []).length;
    const totalCount = (state.jobs || []).length;
    if (roamingIngestStat) {
        roamingIngestStat.textContent = `Photos captured tonight: ${totalCount}${pendingCount > 0 ? ` • ${pendingCount} waiting for print choice` : ""}`;
    }

    if (isVisible(lightboxModal)) {
        syncLightboxContent(state);
    }
}

function toggleStandbyQr() {
    standbyShowQr = !standbyShowQr;
    localStorage.setItem("ppbStandbyQrEnabled", standbyShowQr ? "true" : "false");
    updateStandbyQrUI();
}

function updateStandbyQrUI() {
    if (roamingQrPanel) roamingQrPanel.classList.toggle("hidden", !standbyShowQr);
    if (roamingMain) roamingMain.classList.toggle("qr-hidden", !standbyShowQr);
    if (btnStandbyQrToggle) {
        btnStandbyQrToggle.textContent = standbyShowQr ? "Hide Gallery QR" : "Show Gallery QR";
    }
    if (roamingSubtitleText) {
        roamingSubtitleText.textContent = standbyShowQr
            ? "Be right back! Scan the keepsake QR code to view and download tonight's Photo Booth portraits directly on your phone."
            : "Be right back! Our photographer is mingling around the celebration capturing candid moments. Photo booth prints & portraits will resume shortly!";
    }
    if (standbyShowQr) {
        const img = document.getElementById("roaming-qr-img");
        if (img) img.src = `/api/gallery-qr.svg?t=${Date.now()}`;
    }
}

function openRoamingOverlay() {
    roamingOverlay.classList.remove("hidden");
    updateStandbyQrUI();
    if (latestState) renderRoamingAndModals(latestState);
}

function closeRoamingOverlay() {
    roamingOverlay.classList.add("hidden");
}

function openQrModal() {
    qrModal.classList.remove("hidden");
    const img = document.getElementById("modal-qr-img");
    if (img) img.src = `/api/gallery-qr.svg?t=${Date.now()}`;
    if (latestState) renderRoamingAndModals(latestState);
}

function closeQrModal() {
    qrModal.classList.add("hidden");
}

function copyPublicGalleryUrl() {
    const url = modalQrUrl?.textContent || "";
    if (!url) return;
    navigator.clipboard.writeText(url).then(() => {
        showToast("Copied guest gallery URL", "success");
    }).catch(() => {
        showToast(url, "info");
    });
}

function openLightbox() {
    if (!currentKeeperId) return;
    lightboxModal.classList.remove("hidden");
    if (latestState) syncLightboxContent(latestState);
}

function closeLightbox() {
    lightboxModal.classList.add("hidden");
}

function syncLightboxContent(state) {
    const pendingJobs = state.pending_copies_jobs || [];
    const allJobs = state.jobs || [];
    const targetJob = pendingJobs.find((j) => j.id === currentKeeperId)
        || allJobs.find((j) => j.id === currentKeeperId);

    if (!targetJob) {
        closeLightbox();
        return;
    }

    lbJobBadge.textContent = `#${String(targetJob.job_number).padStart(4, "0")}`;
    lbOrientBadge.textContent = targetJob.orientation === "portrait" ? "2:3 PORTRAIT" : "3:2 LANDSCAPE";
    lbLabelText.textContent = targetJob.label || targetJob.filename || "";

    const desiredSrc = `/api/jobs/${targetJob.id}/preview?type=framed&v=${encodeURIComponent(targetJob.updated_at || targetJob.id)}`;
    if (lbPreviewImg.dataset.lbSrc !== desiredSrc) {
        lbPreviewImg.dataset.lbSrc = desiredSrc;
        lbPreviewImg.src = desiredSrc;
    }

    const multiPending = currentKeeperMode === "pending" && pendingJobs.length > 1;
    lbPrevBtn.classList.toggle("hidden", !multiPending);
    lbNextBtn.classList.toggle("hidden", !multiPending);
    if (multiPending) {
        const idx = pendingJobs.findIndex((j) => j.id === targetJob.id) + 1;
        lbWaitingBadge.classList.remove("hidden");
        lbWaitingBadge.textContent = `${idx} of ${pendingJobs.length}`;
    } else {
        lbWaitingBadge.classList.add("hidden");
    }

    lbFooterPending.classList.toggle("hidden", currentKeeperMode !== "pending");
}

// --- API Actions ---
async function apiPost(url, body = null) {
    const opts = { method: "POST" };
    if (body !== null) {
        opts.headers = { "Content-Type": "application/json" };
        opts.body = JSON.stringify(body);
    }
    const resp = await fetch(url, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
        throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
}

async function confirmSelectedKeeper(copies) {
    if (!currentKeeperId) return;
    const primaryJobId = currentKeeperId;
    const label = keeperLabelInput.value.trim();
    const pendingJobs = latestState?.pending_copies_jobs || [];
    const otherPendingIds = pendingJobs.filter((j) => j.id !== primaryJobId).map((j) => j.id);

    try {
        if (otherPendingIds.length > 0 && burstUploadOthers) {
            await apiPost("/api/jobs/confirm-batch", {
                primary_job_id: primaryJobId,
                copies,
                digital_only_job_ids: otherPendingIds,
                label,
            });
            showToast(
                copies === 0
                    ? `Confirmed ${1 + otherPendingIds.length} Digital Only`
                    : `Queued ${copies} print${copies > 1 ? "s" : ""} + ${otherPendingIds.length} Digital Only`,
                "success"
            );
        } else {
            await apiPost(`/api/jobs/${primaryJobId}/confirm`, { copies, label });
            showToast(
                copies === 0 ? "Confirmed Digital Only (Zenfolio queued)" : `Queued ${copies} print${copies > 1 ? "s" : ""}`,
                "success"
            );
        }
        labelDirtyForJobId = null;
        selectedPendingJobId = null;
        if (isVisible(lightboxModal)) closeLightbox();
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function confirmAllPendingDigital() {
    const label = keeperLabelInput.value.trim();
    try {
        const res = await apiPost("/api/jobs/confirm-all-digital", label ? { label } : {});
        labelDirtyForJobId = null;
        selectedPendingJobId = null;
        showToast(`Queued ${res.count || 0} keeper(s) as Digital Only`, "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function discardKeeper() {
    if (!currentKeeperId) return;
    const jobId = currentKeeperId;
    try {
        await apiPost(`/api/jobs/${jobId}/discard`);
        labelDirtyForJobId = null;
        selectedPendingJobId = null;
        showToast("Keeper discarded", "info");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function saveCurrentLabel() {
    if (!currentKeeperId) return;
    const label = keeperLabelInput.value.trim();
    try {
        const resp = await fetch(`/api/jobs/${currentKeeperId}/label`, {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ label }),
        });
        if (!resp.ok) throw new Error("Failed to save label");
        labelDirtyForJobId = null;
        showToast("Label saved", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function reprintLatest() {
    if (!currentKeeperId) return;
    await reprintJob(currentKeeperId);
}

async function reprintJob(jobId) {
    try {
        await apiPost(`/api/jobs/${jobId}/reprint`, { copies: 1 });
        showToast("Added +1 copy to print queue", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function cancelJob(jobId) {
    try {
        await apiPost(`/api/jobs/${jobId}/cancel`);
        showToast("Print job cancelled", "info");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function togglePauseResume() {
    const isPaused = latestState?.booth_state?.queue_paused;
    if (isPaused) {
        await resumeQueue();
    } else {
        try {
            await apiPost("/api/printer/pause");
            showToast("Queue paused", "info");
            await pollState();
        } catch (err) {
            showToast(err.message, "error");
        }
    }
}

async function resumeQueue() {
    try {
        await apiPost("/api/printer/resume");
        showToast("Queue resumed", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function reloadTray() {
    try {
        await apiPost("/api/consumables/reload-tray");
        showToast("Paper tray reset to 18/18", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function swapRibbon() {
    try {
        await apiPost("/api/consumables/swap-ribbon");
        showToast("Ink ribbon reset to 54/54", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function toggleZenfolioSync() {
    const currentlyEnabled = Boolean(latestState?.booth_state?.zenfolio_enabled);
    try {
        await apiPost("/api/zenfolio/toggle", { enabled: !currentlyEnabled });
        showToast(`Zenfolio sync ${!currentlyEnabled ? "enabled" : "paused"}`, "info");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

async function retryZenfolioFailed() {
    try {
        const res = await apiPost("/api/zenfolio/retry-failed");
        showToast(`Retrying ${res.requeued || 0} failed upload(s)`, "info");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

// --- Consumables Modal ---
function openConsumablesModal() {
    const booth = latestState?.booth_state || {};
    document.getElementById("input-tray-manual").value = booth.tray_remaining ?? 18;
    document.getElementById("input-ribbon-manual").value = booth.ribbon_remaining ?? 54;
    document.getElementById("consumables-modal").classList.remove("hidden");
}

function closeConsumablesModal() {
    document.getElementById("consumables-modal").classList.add("hidden");
}

async function saveManualConsumables() {
    const tray = parseInt(document.getElementById("input-tray-manual").value, 10);
    const ribbon = parseInt(document.getElementById("input-ribbon-manual").value, 10);
    try {
        await apiPost("/api/consumables/set", {
            tray: Number.isNaN(tray) ? null : tray,
            ribbon: Number.isNaN(ribbon) ? null : ribbon,
        });
        closeConsumablesModal();
        showToast("Updated consumable counts", "success");
        await pollState();
    } catch (err) {
        showToast(err.message, "error");
    }
}

function previewJobInToast(jobNumber) {
    showToast(`Job #${String(jobNumber).padStart(4, "0")}`, "info");
}

// --- Helpers ---
function formatShortTime(isoStr) {
    if (!isoStr) return "";
    try {
        const normalized = isoStr.includes("T") ? isoStr : isoStr.replace(" ", "T") + "Z";
        const dt = new Date(normalized);
        return dt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    } catch (_) {
        return "";
    }
}

function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = `toast toast-${type}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 3000);
}

function escapeHtml(value) {
    if (value === null || value === undefined) return "";
    return String(value).replace(/[&<>"']/g, (ch) => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#039;",
    }[ch]));
}
