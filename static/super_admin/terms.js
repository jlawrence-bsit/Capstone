document.addEventListener("DOMContentLoaded", function () {
  const editorElement = document.getElementById("terms-editor");
  const form = document.getElementById("terms-draft-form");
  const contentInput = document.getElementById("terms-content");

  if (!editorElement || !form || !contentInput || typeof Quill === "undefined") {
    console.error("Quill editor could not be initialized.");
    return;
  }

  const quill = new Quill("#terms-editor", {
    theme: "snow",
    placeholder: "Write your Terms and Conditions here...",
    modules: {
      toolbar: "#terms-toolbar"
    }
  });

  const initialContent = editorElement.dataset.initialContent || "";

  if (initialContent.trim()) {
    quill.clipboard.dangerouslyPasteHTML(initialContent);
  }

  form.addEventListener("submit", function () {
    contentInput.value = quill.root.innerHTML;
  });
});
