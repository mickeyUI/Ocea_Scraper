import { useState } from "react";
import { motion } from "framer-motion";
import {
  X,
  Save,
  Clock,
  Radio,
  ExternalLink,
  Image as ImageIcon,
} from "lucide-react";
import { toast } from "sonner";

export default function OpenPanel({ article, onClose, onSave }) {
  const [title, setTitle] = useState(article.title || "");
  const [content, setContent] = useState(article.content || "");
  const [img, setImg] = useState(article.image || "");
  const [language, setLanguage] = useState(article.language);

  const formatDate = (date) => {
    if (!date) return "Unknown time";

    try {
      return new Date(date).toLocaleString([], {
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "Unknown time";
    }
  };

  const saveEdit = (id) => {
    if (!content) {
      toast.error("article content shouldn't be empty");
      return;
    }
    onSave({
      id: id,
      title: title.trim(),
      content: content,
      language: language,
      image: img,
      source: article.source,
      scrapedAt: article.scrapedAt,
      postedAt: article.postedAt,
    });
  };

  if (!article) return null;
  return (
    <>
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        transition={{ duration: 0.2 }}
        onClick={onClose}
        className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm"
      />

      <motion.aside
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{
          type: "spring",
          stiffness: 300,
          damping: 30,
        }}
        className="fixed right-0 top-0 z-50 flex h-screen w-full max-w-2xl flex-col border-l border-zinc-800 bg-zinc-950 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-zinc-800 px-5 py-4">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100">Article</h2>

            <p className="mt-0.5 text-xs text-zinc-500">
              View and edit article details
            </p>
          </div>

          <button
            onClick={onClose}
            className="rounded-md p-2 text-zinc-500 transition hover:bg-zinc-800 hover:text-zinc-200"
          >
            <X size={18} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          {article.image && (
            <div className="relative h-64 w-full bg-zinc-900">
              <img
                src={article.image}
                alt={article.title || "Article"}
                className="h-full w-full object-cover"
              />

              <div className="absolute bottom-3 left-3 flex items-center gap-2 rounded-md bg-black/70 px-3 py-1.5 text-xs text-zinc-300 backdrop-blur-sm">
                <ImageIcon size={13} />
                Article image
              </div>
            </div>
          )}

          <div className="space-y-6 p-5">
            <div className="flex flex-wrap items-center gap-4 text-xs text-zinc-500">
              <span className="flex items-center gap-1.5">
                <Radio size={13} />
                {article.source || "Unknown source"}
              </span>

              <span className="flex items-center gap-1.5">
                <Clock size={13} />
                {formatDate(article.postedAt)}
              </span>

              {article.category && (
                <span className="rounded-md bg-zinc-800 px-2 py-1 text-zinc-400">
                  {article.category}
                </span>
              )}
            </div>

            <div>
              <label className="mb-2 block text-xs font-medium text-zinc-400">
                Title
              </label>

              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2.5 text-sm text-zinc-100 outline-none transition placeholder:text-zinc-600 focus:border-zinc-600"
                placeholder="Article title"
              />
            </div>

            <div>
              <label className="mb-2 block text-xs font-medium text-zinc-400">
                Content
              </label>

              <textarea
                value={content || ""}
                onChange={(e) => setContent(e.target.value)}
                rows={18}
                className="w-full resize-none rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-3 text-sm leading-6 text-zinc-300 outline-none transition placeholder:text-zinc-600 focus:border-zinc-600"
                placeholder="Article content"
              />
            </div>

            {article.url && (
              <div>
                <label className="mb-2 block text-xs font-medium text-zinc-400">
                  Source URL
                </label>

                <a
                  href={article.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="flex items-center gap-2 break-all rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2.5 text-xs text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200"
                >
                  <ExternalLink size={13} className="shrink-0" />
                  {article.url}
                </a>
              </div>
            )}
          </div>
        </div>

        <div className="flex items-center justify-end gap-3 border-t border-zinc-800 bg-zinc-950 px-5 py-4">
          <button
            onClick={onClose}
            className="rounded-md border border-zinc-800 px-4 py-2 text-xs font-medium text-zinc-400 transition hover:bg-zinc-900 hover:text-zinc-200"
          >
            Cancel
          </button>

          <button
            onClick={() => saveEdit(article.id)}
            className="flex items-center gap-2 rounded-md bg-white px-4 py-2 text-xs font-medium text-black transition hover:bg-zinc-200 active:scale-[0.98]"
          >
            <Save size={14} />
            Save Changes
          </button>
        </div>
      </motion.aside>
    </>
  );
}
