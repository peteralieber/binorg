(() => {
  const MAX_SIZE = 2048;
  const JPEG_QUALITY = 0.86;

  async function convertPhoto(file) {
    const bitmap = await createImageBitmap(file);
    const scale = Math.min(1, MAX_SIZE / Math.max(bitmap.width, bitmap.height));
    const width = Math.max(1, Math.round(bitmap.width * scale));
    const height = Math.max(1, Math.round(bitmap.height * scale));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, width, height);
    context.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();
    return new Promise((resolve, reject) => {
      canvas.toBlob(
        (blob) => blob
          ? resolve(new File([blob], "photo.jpg", { type: "image/jpeg" }))
          : reject(new Error("Photo conversion failed")),
        "image/jpeg",
        JPEG_QUALITY,
      );
    });
  }

  function bindPhotoInput(input) {
    if (input.dataset.photoConverterBound) return;
    input.dataset.photoConverterBound = "true";

    input.addEventListener("change", async () => {
      const file = input.files?.[0];
      if (!file) return;

      const previewId = input.dataset.photoPreview;
      const preview = previewId ? document.getElementById(previewId) : null;
      const objectUrl = URL.createObjectURL(file);
      if (preview) {
        preview.src = objectUrl;
        preview.hidden = false;
      }

      try {
        const converted = await convertPhoto(file);
        const transfer = new DataTransfer();
        transfer.items.add(converted);
        input.files = transfer.files;
      } catch (error) {
        // The server will validate or convert the original if browser conversion fails.
        console.warn("Browser photo conversion unavailable:", error);
      } finally {
        URL.revokeObjectURL(objectUrl);
      }
    });
  }

  function bindAll() {
    document.querySelectorAll("[data-photo-converter]").forEach(bindPhotoInput);
  }

  bindAll();
  document.body?.addEventListener("htmx:afterSwap", bindAll);
})();
