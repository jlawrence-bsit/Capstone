document.addEventListener("DOMContentLoaded", function () {
    const form = document.getElementById("forgot-password-form");
    const email = document.getElementById("email");
    const emailWrap = document.getElementById("email-wrap");
    const emailError = document.getElementById("email-error");

    if (!form || !email || !emailWrap || !emailError) return;

    const emailPattern = /^(?!.*\.\.)[A-Z0-9.!#$%&'*+/=?^_`{|}~-]+@(?:[A-Z0-9](?:[A-Z0-9-]{0,61}[A-Z0-9])?\.)+[A-Z]{2,}$/i;

    function showError(message) {
        emailWrap.classList.add("has-error");
        emailError.textContent = message;
        emailError.hidden = false;
        email.setAttribute("aria-invalid", "true");
    }

    function clearError() {
        emailWrap.classList.remove("has-error");
        emailError.textContent = "";
        emailError.hidden = true;
        email.setAttribute("aria-invalid", "false");
    }

    function validateEmail() {
        const value = email.value.trim();

        if (!value) {
            showError("Please enter your email address.");
            return false;
        }

        if (!emailPattern.test(value) || !email.checkValidity()) {
            showError("Please enter a valid email address.");
            return false;
        }

        clearError();
        return true;
    }

    email.addEventListener("input", function () {
        if (email.value.trim()) {
            clearError();
        }
    });

    email.addEventListener("blur", function () {
        if (email.value.trim()) {
            validateEmail();
        }
    });

    form.addEventListener("submit", function (event) {
        email.value = email.value.trim();

        if (!validateEmail()) {
            event.preventDefault();
            email.focus();
        }
    });
});
