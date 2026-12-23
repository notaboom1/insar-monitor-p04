// Import this in the host's local frontend or wire its URL to a WebView.
export function resultsURL(baseURL, jobId, stageId, productId) {
  const url = new URL(baseURL, location.href);
  url.searchParams.set("job", jobId);
  url.searchParams.set("stage", stageId);
  if (productId) url.searchParams.set("product", productId);
  return url.href;
}

export function stageButton({ jobId, stageId, baseURL = "/", openView }) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Переглянути результати";
  button.dataset.stage = stageId;
  button.addEventListener("click", () => {
    const url = resultsURL(baseURL, jobId, stageId);
    if (openView) openView(url);
    else window.open(url, "_blank", "noopener,noreferrer");
  });
  return button;
}
