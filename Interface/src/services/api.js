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

  return response.json();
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

  // addNote: (note) =>
  //   apiRequest("/AddNote", {
  //     method: "POST",
  //     body: JSON.stringify({
  //       title: note.title,
  //       content: note.content,
  //       tags: note.tags,
  //       source_url: note.source_url || "",
  //       group: note.group,
  //     }),
  //   }),

  clearUnprocessed: () =>
    apiRequest("/clearUnprocessed", {
      method: "DELETE",
    }),
  startScrapping: () =>
    apiRequest("/startScrapping", {
      method: "put",
    }),

  editUnprocessed: (article) =>
    apiRequest("/editUnprocessed", {
      method: "PUT",
      body: JSON.stringify({
        id: article.id,
        content: article.content,
        language: article.language,
        image: article.image,
        source: article.source,
        scrapedAt: article.scrapedAt,
        postedAt: article.postedAt,
      }),
    }),

  // getChats: () =>
  //   apiRequest("/Chats", {
  //     method: "GET",
  //   }),

  process: (queue) =>
    apiRequest("/process", {
      method: "POST",
      body: JSON.stringify({
        queued: queue,
      }),
    }),

  // addChat: (title) =>
  //   apiRequest("/AddChat", {
  //     method: "POST",
  //     body: JSON.stringify({
  //       title,
  //       name: title,
  //     }),
  //   }),

  // deleteChat: (chatid) =>
  //   apiRequest("/DelChat", {
  //     method: "DELETE",
  //     body: JSON.stringify({ id: chatid }),
  //   }),

  // addMessage: (chatId, question, role) =>
  //   apiRequest("/AddMessage", {
  //     method: "POST",
  //     body: JSON.stringify({
  //       conversation_id: chatId,
  //       content: question,
  //       role,
  //     }),
  //   }),

  // groupNotes: () =>
  //   apiRequest("/Group", {
  //     method: "PUT",
  //   }),

  // ungroupNotes: (folder) =>
  //   apiRequest("/UnGroup", {
  //     method: "PUT",
  //     body: JSON.stringify({
  //       group: folder,
  //     }),
  //   }),

  // customGroup: (notes, collectionName) =>
  //   apiRequest("/CustomGroup", {
  //     method: "PUT",
  //     body: JSON.stringify({
  //       notes: notes,
  //       groupName: collectionName,
  //     }),
  //   }),

  // pgSearch: (Question) =>
  //   apiRequest("/search", {
  //     method: "POST",
  //     body: JSON.stringify({
  //       question: Question,
  //     }),
  //   }),
};
