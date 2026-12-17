import { useEffect, useState } from "react";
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

const CATEGORIES = [
  "Politics",
  "Business",
  "Sports",
  "Healthcare",
  "Entertainment",
  "International",
  "Neutral",
  "Technology",
  "Religion",
  "Geopolitics",
  "Military",
  "Regional",
  "Jobs",
  "Collage",
  "Lifestyle",
];

export default function ProcessedPanel({ article, onClose, onSave, viewLanguage = "Amh" }) {
  const [contentLanguage, setContentLanguage] = useState(viewLanguage);
  const [img] = useState(article.headerImage || "");
  const [language] = useState(article.originalLanguage || "");
  const [category, setCategory] = useState(article.category || "Neutral");
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    setContentLanguage(viewLanguage);
  }, [viewLanguage, article?.id]);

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

  const getTextForLanguage = (lang) => {
    if (lang === "En") return article?.textEn || article?.originalText || article?.textAm || "";
    return article?.textAm || article?.originalText || article?.textEn || "";
  };

  const content = getTextForLanguage(contentLanguage);

  const saveEdit = async () => {
    if (!category) {
      toast.error("Please select a category");
      return;
    }
    try {
      setIsSaving(true);
      await onSave({
        id: article.id,
        category,
      });
      toast.success("Category updated");
      onClose();
    } catch (e) {
      toast.error(e?.message || "Failed to update category");
    } finally {
      setIsSaving(false);
    }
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
              View article details and update category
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
          {img && (
            <div className="relative h-64 w-full bg-zinc-900">
              <img
                src={img}
                alt={article.summarizedText || "Article"}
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
                {article.channelSource || "Unknown source"}
              </span>

              <span className="flex items-center gap-1.5">
                <Clock size={13} />
                {formatDate(article.postedAt)}
              </span>

              {category && (
                <span className="rounded-md bg-zinc-800 px-2 py-1 text-zinc-400">
                  {category}
                </span>
              )}
              {language && (
                <span className="rounded-md bg-zinc-800 px-2 py-1 text-zinc-400">
                  Original: {language}
                </span>
              )}
            </div>

            <div>
              <label className="mb-2 block text-xs font-medium text-zinc-400">
                Title
              </label>

              <input
                type="text"
                defaultValue={article.summarizedText || ""}
                readOnly
                className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2.5 text-sm text-zinc-100 outline-none transition placeholder:text-zinc-600"
                placeholder="Article title"
              />
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label className="mb-2 block text-xs font-medium text-zinc-400">
                  Category
                </label>
                <select
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-2.5 text-sm text-zinc-100 outline-none transition focus:border-zinc-600"
                  value={category}
                  onChange={(e) => setCategory(e.target.value)}
                >
                  {CATEGORIES.map((cat) => (
                    <option key={cat} className="bg-zinc-900" value={cat}>
                      {cat}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="mb-2 block text-xs font-medium text-zinc-400">
                  Content Language
                </label>
                <div className="flex rounded-lg border border-zinc-800 bg-zinc-900 p-1">
                  <button
                    type="button"
                    onClick={() => setContentLanguage("Amh")}
                    className={`flex-1 rounded-md px-3 py-2 text-xs font-medium transition ${
                      contentLanguage === "Amh"
                        ? "bg-white text-black"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    Amharic
                  </button>
                  <button
                    type="button"
                    onClick={() => setContentLanguage("En")}
                    className={`flex-1 rounded-md px-3 py-2 text-xs font-medium transition ${
                      contentLanguage === "En"
                        ? "bg-white text-black"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    English
                  </button>
                </div>
              </div>
            </div>

            <div>
              <label className="mb-2 block text-xs font-medium text-zinc-400">
                Content ({contentLanguage === "En" ? "English" : "Amharic"})
              </label>

              <textarea
                value={content || ""}
                readOnly
                rows={18}
                className="w-full resize-none rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-3 text-sm leading-6 text-zinc-300 outline-none transition placeholder:text-zinc-600"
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
            onClick={saveEdit}
            disabled={isSaving}
            className="flex items-center gap-2 rounded-md bg-white px-4 py-2 text-xs font-medium text-black transition hover:bg-zinc-200 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
          >
            <Save size={14} />
            {isSaving ? "Saving..." : "Save Category"}
          </button>
        </div>
      </motion.aside>
    </>
  );
}
