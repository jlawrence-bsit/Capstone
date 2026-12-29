/* Printable records (templates/shared/_record_print.html): the Print button opens the browser's print dialog,
   where the record can also be saved as PDF. */
document.addEventListener("click", function (event) {
  if (event.target.closest("[data-print]")) { window.print(); }
});
