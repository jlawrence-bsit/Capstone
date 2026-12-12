document.addEventListener("DOMContentLoaded", function () {
    const form = document.getElementById("verify-otp-form");
    const otp = document.getElementById("otp");
    const otpWrap = document.getElementById("otp-wrap");
    const otpError = document.getElementById("otp-error");

    if (!form || !otp || !otpWrap || !otpError) return;

    const submit = document.getElementById("verify-submit");
    const countdown = document.getElementById("otp-countdown");
    const remaining = document.getElementById("otp-remaining");
    const resend = document.getElementById("resend-button");
    const resendNote = document.getElementById("resend-note");

    function showError(message) {
        otpWrap.classList.add("has-error");
        otpError.textContent = message;
        otpError.hidden = false;
        otp.setAttribute("aria-invalid", "true");
    }

    function clearError() {
        otpWrap.classList.remove("has-error");
        otpError.textContent = "";
        otpError.hidden = true;
        otp.setAttribute("aria-invalid", "false");
    }

    otp.addEventListener("input", function () {
        this.value = this.value.replace(/\D/g, "").slice(0, 6);

        if (this.value.length > 0) {
            clearError();
        }
    });

    form.addEventListener("submit", function (event) {
        const code = otp.value.trim();

        if (!code) {
            event.preventDefault();
            showError("Please enter your 6-digit verification code.");
            otp.focus();
            return;
        }

        if (!/^\d{6}$/.test(code)) {
            event.preventDefault();
            showError("Please enter a valid 6-digit verification code.");
            otp.focus();
            return;
        }

        clearError();

        // Prevent a second submission while the first is being processed.
        if (submit) {
            submit.textContent = "Verifying...";
            window.setTimeout(function () { submit.disabled = true; }, 0);
        }
    });

    // Code expiry countdown (mm:ss).
    if (countdown && remaining) {
        let seconds = parseInt(countdown.getAttribute("data-seconds"), 10) || 0;

        function format(total) {
            return String(Math.floor(total / 60)).padStart(2, "0") + ":" + String(total % 60).padStart(2, "0");
        }

        function tick() {
            if (seconds <= 0) {
                countdown.textContent = "This code has expired. Request a new one.";
                countdown.classList.add("is-expired");
                if (submit) submit.disabled = true;
                return;
            }

            remaining.textContent = format(seconds);
            seconds -= 1;
            window.setTimeout(tick, 1000);
        }

        tick();
    }

    // Resend cooldown.
    if (resend && resendNote) {
        let wait = parseInt(resend.getAttribute("data-cooldown"), 10) || 0;

        function updateResend() {
            var label = resend.getAttribute("data-label") || "Resend code";
            if (wait > 0) {
                resend.disabled = true;
                resend.textContent = label + " in " + wait + "s";
                resendNote.textContent = wait % 15 === 0 ? "You can request another code in " + wait + " seconds" : resendNote.textContent;
                wait -= 1;
                window.setTimeout(updateResend, 1000);
            } else {
                if (!resend.hasAttribute("data-locked")) resend.disabled = resend.hasAttribute("data-unavailable");
                resend.textContent = label;
                resendNote.textContent = "";
            }
        }

        if (resend.disabled && wait === 0) resend.setAttribute("data-unavailable", "");
        updateResend();
    }
});
