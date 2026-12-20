document.addEventListener("DOMContentLoaded", () => {
  document.body.addEventListener("htmx:beforeRequest", (event) => {
    const button = event.detail.elt;
    if (!button.matches("[data-print-button]")) return;

    button.disabled = true;
    const status = document.querySelector(button.getAttribute("hx-target"));
    if (status) status.textContent = "Connecting to printer...";
  });

  document.body.addEventListener("htmx:afterRequest", (event) => {
    const button = event.detail.elt;
    if (!button.matches("[data-print-button]")) return;

    button.disabled = false;
    const status = document.querySelector(button.getAttribute("hx-target"));
    if (!status) return;

    const response = event.detail.xhr;
    if (response.status >= 200 && response.status < 300) {
      status.textContent = response.responseText.trim();
      return;
    }
    const detail = response.responseText.trim();
    status.textContent = detail
      ? `Printing did not complete: ${detail}`
      : "Printing did not complete: unable to reach the printer service.";
  });
});
