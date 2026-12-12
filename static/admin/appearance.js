// Saved image URLs are supplied by the template through data attributes on this script tag.
const pageConfig = document.currentScript.dataset;

// Messages appear as the system notification (top centre) instead of a browser alert.
function notify(message) {
  if (typeof window.showToast === "function") {
    window.showToast("error", message);
  }
}

document.addEventListener("DOMContentLoaded", function () {

  // Theme color preview

  const colorFields = [
    {
      picker: document.getElementById("primary_color_picker"),
      input: document.getElementById("primary_color"),
      variable: "--theme-primary",
      previewVariable: "--preview-primary",
      hexSelector: ".primary-preview-hex",
      swatchSelector: ".primary-swatch"
    },
    {
      picker: document.getElementById("secondary_color_picker"),
      input: document.getElementById("secondary_color"),
      variable: "--theme-accent",
      previewVariable: "--preview-accent",
      hexSelector: ".accent-preview-hex",
      swatchSelector: ".accent-swatch"
    }
  ];

  const themePreview = document.getElementById("themePreview");

  colorFields.forEach(function (field) {
    if (!field.picker || !field.input) return;

    function updatePreview(value) {
      document.documentElement.style.setProperty(
        field.variable,
        value
      );

      if (!themePreview) return;

      themePreview.style.setProperty(
        field.previewVariable,
        value
      );

      const hexLabel = themePreview.querySelector(field.hexSelector);
      const swatch = themePreview.querySelector(field.swatchSelector);

      if (hexLabel) {
        hexLabel.textContent = value.toUpperCase();
      }

      if (swatch) {
        swatch.style.backgroundColor = value;
      }
    }

    updatePreview(field.input.value);

    field.picker.addEventListener("input", function () {
      field.input.value = field.picker.value.toUpperCase();
      updatePreview(field.picker.value);
    });

    field.input.addEventListener("input", function () {
      const value = field.input.value.trim();

      if (/^#[0-9A-Fa-f]{6}$/.test(value)) {
        field.picker.value = value;
        updatePreview(value);
      }
    });
  });


  // Background image preview and upload

  const fileInput = document.getElementById("background_image");
  const selectedFile = document.getElementById("selectedFile");
  const selectedFileName = document.getElementById("selectedFileName");
  const removeButton = document.getElementById("removeSelectedFile");
  const uploadButton = document.getElementById("uploadBackgroundButton");

  const previewImage = document.getElementById("currentBackgroundImage");
  const livePreviewImage = document.getElementById("previewBackgroundImage");

  const savedBackground = pageConfig.savedBackground;

  let temporaryPreviewUrl = null;

  function clearTemporaryPreview() {
    if (temporaryPreviewUrl) {
      URL.revokeObjectURL(temporaryPreviewUrl);
      temporaryPreviewUrl = null;
    }
  }

  function updateBackgroundPreview(source) {
    if (previewImage) {
      previewImage.src = source;
    }

    if (livePreviewImage) {
      livePreviewImage.src = source;
    }
  }

  function resetFileSelection() {
    if (fileInput) {
      fileInput.value = "";
    }

    if (selectedFile) {
      selectedFile.hidden = true;
    }

    if (uploadButton) {
      uploadButton.disabled = true;
    }

    clearTemporaryPreview();
    updateBackgroundPreview(savedBackground);
  }

  if (fileInput) {
    fileInput.addEventListener("change", function () {
      const file = fileInput.files && fileInput.files[0];

      if (!file) {
        resetFileSelection();
        return;
      }

      const allowedTypes = [
        "image/jpeg",
        "image/png",
        "image/webp"
      ];

      const maxSize = 5 * 1024 * 1024;

      if (!allowedTypes.includes(file.type)) {
        notify("Please select a JPG, PNG, or WebP image.");
        resetFileSelection();
        return;
      }

      if (file.size > maxSize) {
        notify("The image must not exceed 5 MB.");
        resetFileSelection();
        return;
      }

      clearTemporaryPreview();

      temporaryPreviewUrl = URL.createObjectURL(file);
      updateBackgroundPreview(temporaryPreviewUrl);

      selectedFileName.textContent = file.name;
      selectedFile.hidden = false;
      uploadButton.disabled = false;
    });
  }

  if (removeButton) {
    removeButton.addEventListener("click", resetFileSelection);
  }

  const uploadForm = document.getElementById("backgroundUploadForm");

  if (uploadForm) {
    uploadForm.addEventListener("submit", function (event) {
      if (!fileInput.files || !fileInput.files.length) {
        event.preventDefault();
        notify("Please choose an image first.");
      }
    });
  }


  // System logo preview and upload

  const logoInput = document.getElementById("logo_image");
  const selectedLogoFile = document.getElementById("selectedLogoFile");
  const selectedLogoFileName = document.getElementById("selectedLogoFileName");
  const removeLogoButton = document.getElementById("removeSelectedLogo");
  const uploadLogoButton = document.getElementById("uploadLogoButton");

  const currentLogoImage = document.getElementById("currentLogoImage");
  const previewLogoImage = document.getElementById("previewLogoImage");
  const livePreviewLogo = document.getElementById("livePreviewLogo");

  const savedLogo = pageConfig.savedLogo;

  let temporaryLogoPreviewUrl = null;

  function clearTemporaryLogoPreview() {
    if (temporaryLogoPreviewUrl) {
      URL.revokeObjectURL(temporaryLogoPreviewUrl);
      temporaryLogoPreviewUrl = null;
    }
  }

  function updateLogoPreview(source) {
    [
      currentLogoImage,
      previewLogoImage,
      livePreviewLogo
    ].forEach(function (image) {
      if (image) {
        image.src = source;
      }
    });
  }

  function resetLogoSelection() {
    if (logoInput) {
      logoInput.value = "";
    }

    if (selectedLogoFile) {
      selectedLogoFile.hidden = true;
    }

    if (uploadLogoButton) {
      uploadLogoButton.disabled = true;
    }

    clearTemporaryLogoPreview();
    updateLogoPreview(savedLogo);
  }

  if (logoInput) {
    logoInput.addEventListener("change", function () {
      const file = logoInput.files && logoInput.files[0];

      if (!file) {
        resetLogoSelection();
        return;
      }

      const allowedTypes = [
        "image/jpeg",
        "image/png",
        "image/webp"
      ];

      const maxSize = 5 * 1024 * 1024;

      if (!allowedTypes.includes(file.type)) {
        notify("Please select a JPG, PNG, or WebP logo image.");
        resetLogoSelection();
        return;
      }

      if (file.size > maxSize) {
        notify("The logo image must not exceed 5 MB.");
        resetLogoSelection();
        return;
      }

      clearTemporaryLogoPreview();

      temporaryLogoPreviewUrl = URL.createObjectURL(file);
      updateLogoPreview(temporaryLogoPreviewUrl);

      selectedLogoFileName.textContent = file.name;
      selectedLogoFile.hidden = false;
      uploadLogoButton.disabled = false;
    });
  }

  if (removeLogoButton) {
    removeLogoButton.addEventListener("click", resetLogoSelection);
  }

  const logoUploadForm = document.getElementById("logoUploadForm");

  if (logoUploadForm) {
    logoUploadForm.addEventListener("submit", function (event) {
      if (!logoInput.files || !logoInput.files.length) {
        event.preventDefault();
        notify("Please choose a logo image first.");
      }
    });
  }

  window.addEventListener("beforeunload", function () {
    clearTemporaryPreview();
    clearTemporaryLogoPreview();
  });

});

// Theme presets fill the colour fields and reuse the live preview above.
document.addEventListener("DOMContentLoaded", function () {
  const presets = document.querySelectorAll("[data-theme-preset]");

  presets.forEach(function (button) {
    button.addEventListener("click", function () {
      [
        ["primary_color_picker", button.dataset.primary],
        ["secondary_color_picker", button.dataset.accent]
      ].forEach(function (pair) {
        const picker = document.getElementById(pair[0]);

        if (!picker) return;

        picker.value = pair[1].toLowerCase();
        picker.dispatchEvent(new Event("input", { bubbles: true }));
      });

      presets.forEach(function (other) {
        other.setAttribute("aria-pressed", other === button ? "true" : "false");
      });
    });
  });
});
