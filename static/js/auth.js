
(function () {
  "use strict";

  /* =========================================================
     PASSWORD VISIBILITY
  ========================================================= */

  document.querySelectorAll(".toggle-pw").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var el = document.getElementById(btn.dataset.target);

      if (!el) return;

      el.type = el.type === "password" ? "text" : "password";
      btn.classList.toggle("on", el.type === "text");
    });
  });


  /* =========================================================
     REGISTRATION
  ========================================================= */

  var form = document.getElementById("register-form");

  if (form) {
    var steps = Array.from(form.querySelectorAll(".register-step"));

    var activeStep = steps.find(function (step) {
      return step.classList.contains("active");
    });

    var currentStep = Number(
      (activeStep || steps[0] || {}).dataset?.step || 1
    );

    var certificate = document.getElementById("certificate");
    var fileName = document.getElementById("file-name");
    var uploadArea = document.getElementById("certificate-upload");

    var removeFileButton = document.getElementById("remove-certificate");

    var emailInput = document.getElementById("email");
    var passwordInput = document.getElementById("password");
    var confirmInput = document.getElementById("confirm_password");

    var emailCheckRequest = null;
    var emailCheckValue = "";
    var emailCheckValid = false;

    var phoneInput = document.getElementById("phone");
    var phoneCheckRequest = null;
    var phoneCheckValue = "";
    var phoneCheckValid = false;
    /* =====================================================
       FIELD ERROR HELPERS
    ===================================================== */

    function getFieldContainer(field) {
      if (!field) return null;

      return field.closest(".field");
    }

    function getErrorElement(field) {
      var container = getFieldContainer(field);

      if (!container) return null;

      var error = container.querySelector(".client-error");

      if (!error) {
        error = document.createElement("p");
        error.className = "error-text client-error";
        error.setAttribute("role", "alert");
        container.appendChild(error);
      }

      return error;
    }

    function showFieldError(field, message) {
      if (!field) return;

      var container = getFieldContainer(field);
      var error = getErrorElement(field);

      if (container) {
        var wrap = container.querySelector(".input-wrap");

        if (wrap) {
          wrap.classList.add("has-error");
        }
      }

      if (error) {
        error.textContent = message;
        error.hidden = false;
      }

      field.setAttribute("aria-invalid", "true");
    }

    function clearFieldError(field) {
      if (!field) return;

      var container = getFieldContainer(field);

      if (!container) return;

      var wrap = container.querySelector(".input-wrap");

      if (wrap) {
        wrap.classList.remove("has-error");
      }

      var error = container.querySelector(".client-error");

      if (error) {
        error.textContent = "";
        error.hidden = true;
      }

      field.removeAttribute("aria-invalid");
    }

    function clearSectionErrors(section) {
      if (!section) return;

      section.querySelectorAll(".client-error").forEach(function (error) {
        error.textContent = "";
        error.hidden = true;
      });

      section.querySelectorAll(".input-wrap.has-error").forEach(function (wrap) {
        wrap.classList.remove("has-error");
      });

      section.querySelectorAll('[aria-invalid="true"]').forEach(function (field) {
        field.removeAttribute("aria-invalid");
      });
    }


    /* =====================================================
       CERTIFICATE UPLOAD
    ===================================================== */

    function showCertificateError(message) {
      if (uploadArea) {
        uploadArea.classList.add("has-error");
      }

      if (fileName) {
        fileName.textContent = message;
        fileName.classList.remove("has-file");
        fileName.classList.add("error-text");
      }
    }

    function clearCertificateError() {
      if (uploadArea) {
        uploadArea.classList.remove("has-error");
      }

      if (fileName) {
        fileName.classList.remove("error-text");
      }
    }

    function resetCertificateDisplay() {
      if (certificate) {
        certificate.value = "";
      }

      if (fileName) {
        fileName.textContent = "No file selected";
        fileName.classList.remove("has-file", "error-text");
      }

      if (removeFileButton) {
        removeFileButton.hidden = true;
      }

      clearCertificateError();
    }

    function validateCertificateFile(file) {
      if (!file) {
        return "Please choose your appointment certificate.";
      }

      var extension = file.name.split(".").pop().toLowerCase();
      var allowedExtensions = ["pdf", "jpg", "jpeg", "png"];

      if (!allowedExtensions.includes(extension)) {
        return "Only PDF, JPG or PNG files are allowed.";
      }

      if (file.size === 0) {
        return "The selected file is empty.";
      }

      if (file.size > 5 * 1024 * 1024) {
        return "File must not exceed 5 MB.";
      }

      return null;
    }

    function displaySelectedFile(file) {
      if (!fileName || !file) return;

      clearCertificateError();

      var sizeInMB = (file.size / (1024 * 1024)).toFixed(2);

      fileName.textContent = file.name + " (" + sizeInMB + " MB)";
      fileName.classList.add("has-file");

      if (removeFileButton) {
        removeFileButton.hidden = false;
      }
    }

    function processCertificate(file) {
      if (!file) return false;

      var error = validateCertificateFile(file);

      if (error) {
        resetCertificateDisplay();
        showCertificateError(error);
        return false;
      }

      displaySelectedFile(file);
      return true;
    }

    if (certificate) {
      certificate.addEventListener("change", function () {
        var selectedFile = certificate.files[0];

        if (!selectedFile) {
          resetCertificateDisplay();
          return;
        }

        processCertificate(selectedFile);
      });
    }

    /* Drag-and-drop */

    if (uploadArea && certificate) {
      uploadArea.addEventListener("dragenter", function (event) {
        event.preventDefault();
        uploadArea.classList.add("drag-over");
      });

      uploadArea.addEventListener("dragover", function (event) {
        event.preventDefault();

        if (event.dataTransfer) {
          event.dataTransfer.dropEffect = "copy";
        }

        uploadArea.classList.add("drag-over");
      });

      uploadArea.addEventListener("dragleave", function (event) {
        if (!uploadArea.contains(event.relatedTarget)) {
          uploadArea.classList.remove("drag-over");
        }
      });

      uploadArea.addEventListener("drop", function (event) {
        event.preventDefault();
        uploadArea.classList.remove("drag-over");

        var droppedFile = event.dataTransfer?.files?.[0];

        if (!droppedFile) return;

        var error = validateCertificateFile(droppedFile);

        if (error) {
          resetCertificateDisplay();
          showCertificateError(error);
          return;
        }

        try {
          var transfer = new DataTransfer();

          transfer.items.add(droppedFile);
          certificate.files = transfer.files;

          processCertificate(certificate.files[0]);

        } catch (error) {
          resetCertificateDisplay();

          showCertificateError(
            "Unable to attach this file. Please use Choose File instead."
          );
        }
      });
    }

    /* Remove selected certificate */

    if (removeFileButton && certificate) {
      removeFileButton.addEventListener("click", function () {
        resetCertificateDisplay();
      });
    }


    /* =====================================================
       EMAIL VALIDATION
    ===================================================== */

    function validateEmailFormat(value) {
      var email = value.trim();

      if (!email) {
        return "Email address is required.";
      }

      if (email.length > 255) {
        return "Email address must not exceed 255 characters.";
      }

      var pattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

      if (!pattern.test(email)) {
        return "Enter a valid email address.";
      }

      return null;
    }

    async function checkEmailAvailability() {
      if (!emailInput) return false;

      if (emailInput.readOnly) {
        return true;
      }

      var value = emailInput.value.trim();

      var formatError = validateEmailFormat(value);

      if (formatError) {
        showFieldError(emailInput, formatError);
        emailCheckValid = false;
        return false;
      }

      if (emailCheckValue === value && emailCheckValid) {
        return true;
      }

      clearFieldError(emailInput);

      var csrfToken = form.querySelector(
        'input[name="csrf_token"]'
      );

      var emailCheckUrl =
        form.dataset.emailCheckUrl || "/register/check-email";

      if (emailCheckRequest) {
        emailCheckRequest.abort();
      }

      emailCheckRequest = new AbortController();

      try {
        var body = new URLSearchParams();

        body.append("email", value);

        if (csrfToken) {
          body.append("csrf_token", csrfToken.value);
        }

        var response = await fetch(emailCheckUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Requested-With": "XMLHttpRequest"
          },
          body: body.toString(),
          signal: emailCheckRequest.signal
        });

        if (!response.ok) {
          showFieldError(
            emailInput,
            "Unable to verify this email right now. Please try again."
          );

          emailCheckValid = false;
          return false;
        }

        var result = await response.json();

        if (emailInput.value.trim() !== value) {
          return false;
        }

        if (!result.valid) {
          showFieldError(
            emailInput,
            result.message || "This email address cannot be used."
          );

          emailCheckValid = false;
          emailCheckValue = value;

          return false;
        }

        clearFieldError(emailInput);

        emailCheckValue = value;
        emailCheckValid = true;

        return true;

      } catch (error) {
        if (error.name === "AbortError") {
          return false;
        }

        showFieldError(
          emailInput,
          "Unable to verify this email right now. Please try again."
        );

        emailCheckValid = false;

        return false;

      } finally {
        emailCheckRequest = null;
      }
    }

    /* =====================================================
       MOBILE NUMBER VALIDATION (Philippine mobile numbers)
    ===================================================== */

    function validatePhoneFormat(value) {
      var cleaned = value.replace(/[\s\-().]/g, "");

      if (!cleaned || cleaned === "+63") {
        return "Mobile number is required.";
      }

      if (!/^\+?\d+$/.test(cleaned)) {
        return "Use digits only, for example +63 917 123 4567.";
      }

      var national = cleaned;

      if (national.indexOf("+63") === 0) {
        national = national.slice(3);
      } else if (national.indexOf("63") === 0) {
        national = national.slice(2);
      } else if (national.charAt(0) === "0") {
        national = national.slice(1);
      }

      if (!/^9\d{9}$/.test(national)) {
        return "Enter a valid Philippine mobile number, for example +63 917 123 4567.";
      }

      return null;
    }

    async function checkPhoneAvailability() {
      if (!phoneInput) return true;

      var value = phoneInput.value.trim();
      var formatError = validatePhoneFormat(value);

      if (formatError) {
        showFieldError(phoneInput, formatError);
        phoneCheckValid = false;
        return false;
      }

      if (phoneCheckValue === value && phoneCheckValid) {
        return true;
      }

      clearFieldError(phoneInput);

      if (phoneCheckRequest) {
        phoneCheckRequest.abort();
      }

      phoneCheckRequest = new AbortController();

      try {
        var csrfToken = form.querySelector('input[name="csrf_token"]');
        var body = new URLSearchParams();

        body.append("phone", value);

        if (csrfToken) {
          body.append("csrf_token", csrfToken.value);
        }

        var response = await fetch(form.dataset.phoneCheckUrl || "/register/check-phone", {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded",
            "X-Requested-With": "XMLHttpRequest"
          },
          body: body.toString(),
          signal: phoneCheckRequest.signal
        });

        if (!response.ok) {
          showFieldError(phoneInput, "Unable to check this number right now. Please try again.");
          phoneCheckValid = false;
          return false;
        }

        var result = await response.json();

        if (phoneInput.value.trim() !== value) {
          return false;
        }

        phoneCheckValue = value;

        if (!result.valid) {
          showFieldError(phoneInput, result.message || "This mobile number cannot be used.");
          phoneCheckValid = false;
          return false;
        }

        clearFieldError(phoneInput);
        phoneCheckValid = true;
        return true;

      } catch (error) {
        if (error.name === "AbortError") {
          return false;
        }

        showFieldError(phoneInput, "Unable to check this number right now. Please try again.");
        phoneCheckValid = false;
        return false;

      } finally {
        phoneCheckRequest = null;
      }
    }

    /* Mobile numbers are always shown and sent as +63 9XX XXX XXXX; the +63 prefix cannot be removed. */
    function formatPhone(raw) {
      var digits = String(raw || "").replace(/\D/g, "");

      if (digits.indexOf("63") === 0) {
        digits = digits.slice(2);
      } else if (digits.charAt(0) === "0") {
        digits = digits.slice(1);
      }

      digits = digits.slice(0, 10);

      var parts = [digits.slice(0, 3), digits.slice(3, 6), digits.slice(6, 10)].filter(Boolean);

      return "+63 " + parts.join(" ");
    }

    if (phoneInput && phoneInput.hasAttribute("data-phone-mask")) {
      phoneInput.value = formatPhone(phoneInput.value);

      phoneInput.addEventListener("input", function () {
        phoneInput.value = formatPhone(phoneInput.value);
      });

      phoneInput.addEventListener("keydown", function (event) {
        var atPrefix = (phoneInput.selectionStart || 0) <= 4 && phoneInput.selectionStart === phoneInput.selectionEnd;

        if ((event.key === "Backspace" && atPrefix) || (event.key === "Delete" && (phoneInput.selectionStart || 0) < 4)) {
          event.preventDefault();
        }
      });

      phoneInput.addEventListener("focus", function () {
        window.setTimeout(function () {
          if ((phoneInput.selectionStart || 0) < 4) {
            phoneInput.setSelectionRange(phoneInput.value.length, phoneInput.value.length);
          }
        }, 0);
      });
    }

    if (phoneInput) {
      phoneInput.addEventListener("input", function () {
        phoneCheckValid = false;
        phoneCheckValue = "";

        if (phoneCheckRequest) {
          phoneCheckRequest.abort();
          phoneCheckRequest = null;
        }

        clearFieldError(phoneInput);
      });

      phoneInput.addEventListener("blur", function () {
        if (phoneInput.value.replace(/[^0-9]/g, "").replace(/^63/, "")) {
          checkPhoneAvailability();
        }
      });
    }

    if (emailInput) {
      emailInput.addEventListener("input", function () {
        emailCheckValid = false;
        emailCheckValue = "";

        if (emailCheckRequest) {
          emailCheckRequest.abort();
          emailCheckRequest = null;
        }

        clearFieldError(emailInput);
      });

      emailInput.addEventListener("blur", function () {
        if (emailInput.value.trim()) {
          checkEmailAvailability();
        }
      });
    }


    /* =====================================================
       PASSWORD VALIDATION
    ===================================================== */

    function validatePasswordField() {
      if (!passwordInput) return true;

      var password = passwordInput.value;

      var shortest = passwordInput.minLength > 0 ? passwordInput.minLength : 8;

      if (password.length < shortest) {
        showFieldError(
          passwordInput,
          "Password must be at least " + shortest + " characters."
        );

        return false;
      }

      if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) {
        showFieldError(
          passwordInput,
          "Password must include both letters and numbers."
        );

        return false;
      }

      clearFieldError(passwordInput);

      return true;
    }

    function validateConfirmPassword() {
      if (!confirmInput || !passwordInput) return true;

      if (confirmInput.value !== passwordInput.value) {
        showFieldError(
          confirmInput,
          "Passwords do not match."
        );

        return false;
      }

      clearFieldError(confirmInput);

      return true;
    }

    if (passwordInput) {
      passwordInput.addEventListener("input", function () {
        validatePasswordField();

        if (confirmInput && confirmInput.value) {
          validateConfirmPassword();
        }
      });

      passwordInput.addEventListener("blur", validatePasswordField);
    }

    if (confirmInput) {
      confirmInput.addEventListener("input", validateConfirmPassword);
      confirmInput.addEventListener("blur", validateConfirmPassword);
    }


    /* =====================================================
       PERSONAL INFORMATION VALIDATION
    ===================================================== */

    function validateNameField(field, label, maxLength, required) {
      if (!field) return true;

      var value = field.value.trim();

      if (required && !value) {
        showFieldError(field, label + " is required.");
        return false;
      }

      if (value.length > maxLength) {
        showFieldError(
          field,
          label + " must not exceed " + maxLength + " characters."
        );

        return false;
      }

      clearFieldError(field);

      return true;
    }

    function validateStepOne() {
      var valid = true;

      var firstName = document.getElementById("first_name");
      var middleName = document.getElementById("middle_name");
      var lastName = document.getElementById("last_name");
      var suffix = document.getElementById("suffix");

      if (!validateNameField(firstName, "First name", 100, true)) {
        valid = false;
      }

      if (!validateNameField(middleName, "Middle name", 100, false)) {
        valid = false;
      }

      if (!validateNameField(lastName, "Last name", 100, true)) {
        valid = false;
      }

      if (!validateNameField(suffix, "Suffix", 20, false)) {
        valid = false;
      }

      if (emailInput) {
        var formatError = validateEmailFormat(emailInput.value);

        if (formatError) {
          showFieldError(emailInput, formatError);
          valid = false;
        } else {
          clearFieldError(emailInput);
        }
      }

      if (phoneInput) {
        var phoneFormatError = validatePhoneFormat(phoneInput.value);

        if (phoneFormatError) {
          showFieldError(phoneInput, phoneFormatError);
          valid = false;
        } else {
          clearFieldError(phoneInput);
        }
      }

      return valid;
    }


    /* =====================================================
       INSTITUTIONAL INFORMATION VALIDATION
    ===================================================== */

    function validateStepTwo() {
      var position = document.getElementById("position");
      var valid = true;

      if (position && !position.value) {
        showFieldError(position, "Select your institutional position.");
        valid = false;
      } else if (position) {
        clearFieldError(position);
      }

      var certificateOptional = form && form.dataset.certificateOptional === "true";

      if (!certificate || !certificate.files.length) {
        if (!certificateOptional) {
          showCertificateError(
            "Please choose your appointment certificate."
          );

          valid = false;
        }

      } else {
        var error = validateCertificateFile(certificate.files[0]);

        if (error) {
          showCertificateError(error);
          valid = false;
        }
      }

      return valid;
    }


    /* =====================================================
       SECURITY VALIDATION
    ===================================================== */

    function validateStepThree() {
      var valid = true;

      if (!validatePasswordField()) {
        valid = false;
      }

      if (!validateConfirmPassword()) {
        valid = false;
      }

      var checkbox = document.getElementById("terms-checkbox");
      var hiddenTerms = document.getElementById("terms-accepted");
      var hiddenTermsRead = document.getElementById("terms-read");

      if (
        !checkbox ||
        !checkbox.checked ||
        !hiddenTerms ||
        hiddenTerms.value !== "yes" ||
        !hiddenTermsRead ||
        hiddenTermsRead.value !== "yes" ||
        !isCurrentTermsVersion()
      ) {
        var termsState = document.getElementById("terms-state");

        if (termsState) {
          termsState.textContent =
            "You must read and accept the current Terms and Conditions.";

          termsState.classList.add("error-text");
        }

        valid = false;
      }

      return valid;
    }


    /* =====================================================
       STEP NAVIGATION
    ===================================================== */

    function showStep(number) {
      currentStep = number;

      steps.forEach(function (step) {
        step.classList.toggle(
          "active",
          Number(step.dataset.step) === number
        );
      });

      document.querySelectorAll("[data-step-indicator]").forEach(
        function (indicator) {
          indicator.classList.toggle(
            "active",
            Number(indicator.dataset.stepIndicator) === number
          );
        }
      );

      var section = steps.find(function (step) {
        return Number(step.dataset.step) === number;
      });

      var firstInput = section?.querySelector(
        "input:not([type=hidden]):not([type=file]), select"
      );

      if (firstInput) {
        setTimeout(function () {
          firstInput.focus({ preventScroll: true });
        }, 50);
      }
    }

    async function validateCurrentStep() {
      if (currentStep === 1) {
        if (!validateStepOne()) {
          return false;
        }

        var emailOk = true;

        if (emailInput && !emailInput.readOnly) {
          emailOk = await checkEmailAvailability();
        }

        var phoneOk = await checkPhoneAvailability();

        return emailOk && phoneOk;
      }

      if (currentStep === 2) {
        return validateStepTwo();
      }

      if (currentStep === 3) {
        return validateStepThree();
      }

      return true;
    }

    form.querySelectorAll(".next-step").forEach(function (button) {
      button.addEventListener("click", async function () {
        if (button.disabled) return;

        button.disabled = true;

        try {
          var valid = await validateCurrentStep();

          if (!valid) return;

          showStep(Math.min(3, currentStep + 1));

        } finally {
          button.disabled = false;
        }
      });
    });

    form.querySelectorAll(".prev-step").forEach(function (button) {
      button.addEventListener("click", function () {
        showStep(Math.max(1, currentStep - 1));
      });
    });


    /* =====================================================
       FINAL SUBMISSION
    ===================================================== */

    form.addEventListener("submit", async function (event) {
      var submitButton = document.getElementById("create-account");

      if (!submitButton) return;

      event.preventDefault();

      var originalText = submitButton.textContent;

      submitButton.disabled = true;

      try {
        showStep(1);

        if (!validateStepOne()) {
          return;
        }

        if (emailInput && !emailInput.readOnly) {
          if (!await checkEmailAvailability()) {
            return;
          }
        }

        if (!await checkPhoneAvailability()) {
          return;
        }
        showStep(2);

        if (!validateStepTwo()) {
          return;
        }

        showStep(3);

        if (!validateStepThree()) {
          return;
        }

        var hiddenTerms = document.getElementById("terms-accepted");
        var hiddenTermsRead = document.getElementById("terms-read");

        if (
          !hiddenTerms ||
          hiddenTerms.value !== "yes" ||
          !hiddenTermsRead ||
          hiddenTermsRead.value !== "yes" ||
          !isCurrentTermsVersion()
        ) {
          var termsState = document.getElementById("terms-state");

          if (termsState) {
            termsState.textContent =
              "You must read and accept the current Terms and Conditions.";

            termsState.classList.add("error-text");
          }

          return;
        }

        submitButton.textContent = "Creating account…";

        form.submit();

      } finally {
        if (submitButton.isConnected) {
          submitButton.disabled = false;
          submitButton.textContent = originalText;
        }
      }
    });
  }


  /* =========================================================
     FLOATING NOTIFICATIONS
  ========================================================= */

  function initializeNotifications() {
    var notifications = document.querySelectorAll("[data-toast]");

    notifications.forEach(function (toast) {
      var closeButton = toast.querySelector(".flash-close");
      var duration = toast.classList.contains("flash-error") ? 8000 : 6000;

      var remaining = duration;
      var timer = null;
      var startedAt = 0;
      var dismissed = false;

      var pauseReasons = {
        hover: false,
        focus: false,
        hidden: document.hidden
      };

      function isPaused() {
        return (
          pauseReasons.hover ||
          pauseReasons.focus ||
          pauseReasons.hidden
        );
      }

      function removeToast() {
        if (dismissed) return;

        dismissed = true;
        clearTimeout(timer);

        toast.classList.add("is-hiding");

        function finishRemoval() {
          toast.remove();

          var container = toast.closest(".flashes");

          if (container && !container.querySelector("[data-toast]")) {
            container.remove();
          }
        }

        toast.addEventListener("animationend", finishRemoval, {
          once: true
        });

        setTimeout(function () {
          if (toast.isConnected) {
            finishRemoval();
          }
        }, 350);
      }

      function startTimer() {
        if (dismissed || isPaused() || timer) return;

        startedAt = Date.now();

        timer = setTimeout(removeToast, Math.max(0, remaining));
      }

      function pauseTimer() {
        if (!timer) return;

        clearTimeout(timer);

        remaining -= Date.now() - startedAt;
        timer = null;
      }

      function updateTimer() {
        if (isPaused()) {
          pauseTimer();
        } else {
          startTimer();
        }
      }

      if (closeButton) {
        closeButton.addEventListener("click", removeToast);
      }

      toast.addEventListener("mouseenter", function () {
        pauseReasons.hover = true;
        updateTimer();
      });

      toast.addEventListener("mouseleave", function () {
        pauseReasons.hover = false;
        updateTimer();
      });

      toast.addEventListener("focusin", function () {
        pauseReasons.focus = true;
        updateTimer();
      });

      toast.addEventListener("focusout", function () {
        pauseReasons.focus = false;
        updateTimer();
      });

      document.addEventListener("visibilitychange", function () {
        pauseReasons.hidden = document.hidden;
        updateTimer();
      });

      updateTimer();
    });
  }

  initializeNotifications();


  /* =========================================================
     TERMS AND CONDITIONS
  ========================================================= */

  var dialog = document.getElementById("terms-dialog");

  var termsContent = document.querySelector(
    "#terms-dialog .terms-content"
  );

  var hiddenTerms = document.getElementById("terms-accepted");
  var hiddenTermsRead = document.getElementById("terms-read");
  var hiddenTermsVersion = document.getElementById("terms-version");

  var termsState = document.getElementById("terms-state");

  var openTermsButton = document.getElementById("open-terms");
  var acceptTermsButton = document.getElementById("accept-terms");
  var declineTermsButton = document.getElementById("decline-terms");

  var termsCheckbox = document.getElementById("terms-checkbox");
  var createAccountButton = document.getElementById("create-account");

  var currentTermsVersion = hiddenTermsVersion
    ? hiddenTermsVersion.value.trim()
    : "";

  function isCurrentTermsVersion() {
    return Boolean(
      currentTermsVersion &&
      hiddenTermsVersion &&
      hiddenTermsVersion.value.trim() === currentTermsVersion
    );
  }

  var termsRead = Boolean(
    isCurrentTermsVersion() &&
    hiddenTermsRead &&
    hiddenTermsRead.value === "yes"
  );

  if (!isCurrentTermsVersion()) {
    termsRead = false;

    if (hiddenTermsRead) {
      hiddenTermsRead.value = "";
    }

    if (hiddenTerms) {
      hiddenTerms.value = "";
    }

    if (termsCheckbox) {
      termsCheckbox.checked = false;
    }
  }

  function updateTermsState() {
    var accepted = Boolean(
      isCurrentTermsVersion() &&
      termsRead &&
      termsCheckbox &&
      termsCheckbox.checked
    );

    if (termsCheckbox) {
      termsCheckbox.disabled = !termsRead || !isCurrentTermsVersion();
    }

    if (hiddenTermsRead) {
      hiddenTermsRead.value =
        termsRead && isCurrentTermsVersion() ? "yes" : "";
    }

    if (hiddenTerms) {
      hiddenTerms.value = accepted ? "yes" : "";
    }

    if (acceptTermsButton) {
      acceptTermsButton.disabled =
        !termsRead || !isCurrentTermsVersion();
    }

    if (createAccountButton) {
      createAccountButton.disabled = !accepted;
    }

    if (termsState) {
      if (accepted) {
        termsState.textContent = "Terms accepted.";
      } else if (termsRead && isCurrentTermsVersion()) {
        termsState.textContent =
          "You have read the Terms and Conditions. Check the box to agree.";
      } else {
        termsState.textContent = "";
      }

      termsState.classList.remove("error-text");
    }
  }

  function hasReachedTermsBottom() {
    if (!termsContent) return false;

    return (
      termsContent.scrollTop + termsContent.clientHeight >=
      termsContent.scrollHeight - 2
    );
  }

  function markTermsAsRead() {
    if (
      termsRead ||
      !isCurrentTermsVersion() ||
      !hasReachedTermsBottom()
    ) {
      return;
    }

    termsRead = true;
    updateTermsState();
  }

  if (termsContent) {
    termsContent.addEventListener(
      "scroll",
      markTermsAsRead,
      { passive: true }
    );
  }

  if (openTermsButton && dialog) {
    openTermsButton.addEventListener("click", function () {
      if (typeof dialog.showModal !== "function") return;

      if (!termsRead && termsContent) {
        termsContent.scrollTop = 0;
      }

      updateTermsState();
      dialog.showModal();

      requestAnimationFrame(function () {
        if (!termsRead) {
          markTermsAsRead();
        }
      });
    });
  }

  if (dialog) {
    // Answered with Accept or Decline only: Escape does not close it.
    dialog.addEventListener("cancel", function (event) { event.preventDefault(); });
    dialog.addEventListener("keydown", function (event) { if (event.key === "Escape") event.preventDefault(); });
  }

  if (acceptTermsButton && dialog && termsCheckbox) {
    acceptTermsButton.addEventListener("click", function () {
      if (!termsRead || !isCurrentTermsVersion()) return;

      termsCheckbox.checked = true;
      updateTermsState();

      dialog.close();
    });
  }

  if (declineTermsButton && dialog && termsCheckbox) {
    declineTermsButton.addEventListener("click", function () {
      termsCheckbox.checked = false;
      updateTermsState();

      dialog.close();
    });
  }

  if (termsCheckbox) {
    termsCheckbox.addEventListener("change", function () {
      if (!termsRead || !isCurrentTermsVersion()) {
        termsCheckbox.checked = false;
      }

      updateTermsState();
    });
  }

  updateTermsState();

})();
