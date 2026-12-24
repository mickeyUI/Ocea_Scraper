// const BASE_URL = import.meta.env.VITE_API_URL || "";
const BASE_URL = "http://127.0.0.1:8000";

export async function apiRequest(endpoint, options = {}) {
  // Get the current Supabase session
  const headers = {
    "Content-Type": "application/json",
    ...options.headers,
  };

  const config = {
    ...options,
    headers,
  };

  const response = await fetch(`${BASE_URL}${endpoint}`, config);
  const text = await response.text();
  let data = null;

  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!response.ok) {
    const message =
      (data && typeof data === "object" && (data.detail || data.message)) ||
      `Request failed (${response.status})`;
    throw new Error(message);
  }

  return data;
}

export const api = {
  baseUrl: BASE_URL,

  getUnprocessed: () =>
    apiRequest("/getUnprocessed", {
      method: "GET",
    }),
  getProcessed: () =>
    apiRequest("/getProcessed", {
      method: "GET",
    }),
  getAutoStatus: () =>
    apiRequest("/auto/status", {
      method: "GET",
    }),

  clearUnprocessed: () =>
    apiRequest("/clearUnprocessed", {
      method: "DELETE",
    }),
  startScrapping: () =>
    apiRequest("/startScrapping", {
      method: "PUT",
    }),

  editUnprocessed: (article) =>
    apiRequest("/editUnprocessed", {
      method: "PUT",
      body: JSON.stringify({
        id: article.id,
        title: article.title ?? "",
        content: article.content,
        language: article.language,
        image: article.image,
        source: article.source,
        scrapedAt: article.scrapedAt,
        postedAt: article.postedAt,
      }),
    }),

  process: (queue) =>
    apiRequest("/process", {
      method: "POST",
      body: JSON.stringify({
        queued: queue,
      }),
    }),

  setQueueDecision: ({ id, source, decision }) =>
    apiRequest("/queue/decision", {
      method: "PUT",
      body: JSON.stringify({ id, source, decision }),
    }),

  updateProcessedCategory: (postId, category) =>
    apiRequest(`/updateProcessedCategory/${encodeURIComponent(postId)}`, {
      method: "PUT",
      body: JSON.stringify({ category }),
    }),
};
