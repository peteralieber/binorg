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
    status.textContent =
      response.status > 0
        ? response.responseText.trim()
        : "Unable to reach the printer service.";
  });
});
