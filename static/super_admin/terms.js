document.addEventListener("DOMContentLoaded", function () {
  const editorElement = document.getElementById("terms-editor");
  const form = document.getElementById("terms-draft-form");
  const contentInput = document.getElementById("terms-content");

  if (!editorElement || !form || !contentInput || typeof Quill === "undefined") {
    console.error("Quill editor could not be initialized.");
    return;
  }

  // Font choices are stored as inline font-family styles, so a chosen font travels with the saved text.
  // The values must match the <option> values of the font picker in the template.
  const Font = Quill.import("attributors/style/font");
  Font.whitelist = [
    "Inter, sans-serif",
    "Arial, sans-serif",
    "Roboto, sans-serif",
    "Open Sans, sans-serif",
    "Lato, sans-serif",
    "Georgia, serif",
    "Times New Roman, serif",
    "Verdana, sans-serif"
  ];
  Quill.register(Font, true);

  const quill = new Quill("#terms-editor", {
    theme: "snow",
    placeholder: "Write your Terms and Conditions here...",
    modules: {
      toolbar: {
        container: "#terms-toolbar",
        handlers: {
          undo: function () { this.quill.history.undo(); },
          redo: function () { this.quill.history.redo(); }
        }
      }
    }
  });

  const initialContent = editorElement.dataset.initialContent || "";

  if (initialContent.trim()) {
    quill.clipboard.dangerouslyPasteHTML(initialContent);
  }

  // Loading the saved draft is not an edit: start the undo history after it.
  quill.history.clear();

  form.addEventListener("submit", function () {
    contentInput.value = quill.root.innerHTML;
  });
});
