import { motion } from "framer-motion";
import { GripVertical, Pencil, Trash2, Clock, Radio } from "lucide-react";

export default function QueueCard({ article, position, onRemove, onEdit }) {
  const text = article?.content || "";

  const preview = text
    ? text.trim().split(/\s+/).slice(0, 80).join(" ") +
      (text.trim().split(/\s+/).length > 80 ? "..." : "")
    : "No article text available.";

  const formatDate = (date) => {
    if (!date) return "Unknown time";

    try {
      return new Date(date).toLocaleString([], {
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      });
    } catch {
      return "Unknown time";
    }
  };

  return (
    <motion.article
      layout
      whileHover={{ y: -1 }}
      className="group rounded-lg border border-zinc-800 bg-zinc-900 p-3 transition-colors hover:border-zinc-700"
    >
      <div className="flex gap-3">
        {/* Queue Position */}

        <div className="flex shrink-0 flex-col items-center pt-1">
          <GripVertical size={15} className="mb-1 text-zinc-700" />

          <span className="flex h-6 w-6 items-center justify-center rounded-md bg-zinc-800 text-[11px] font-semibold text-zinc-400">
            {position}
          </span>
        </div>

        {/* Article Content */}

        <div className="min-w-0 flex-1">
          {/* Metadata */}

          <div className="mb-1.5 flex items-center gap-3 text-[11px] text-zinc-500">
            <span className="flex min-w-0 items-center gap-1.5">
              <Radio size={12} />
              <span className="truncate">
                {article?.source || "Unknown source"}
              </span>
            </span>

            <span className="flex shrink-0 items-center gap-1.5">
              <Clock size={12} />
              {formatDate(article?.postedAt)}
            </span>
          </div>

          {/* Title */}

          {article?.title && (
            <h3 className="mb-1.5 line-clamp-2 text-sm font-medium text-zinc-200">
              {article.title}
            </h3>
          )}

          {/* Preview */}

          <p className="line-clamp-3 text-xs leading-5 text-zinc-500">
            {preview}
          </p>

          {/* Actions */}

          <div className="mt-3 flex items-center justify-end gap-2 border-t border-zinc-800 pt-3">
            <button
              onClick={onEdit}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-zinc-500 transition hover:bg-zinc-800 hover:text-zinc-200 active:scale-[0.97]"
            >
              <Pencil size={13} />
              Edit
            </button>

            <button
              onClick={onRemove}
              className="flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs text-zinc-500 transition hover:bg-red-950/40 hover:text-red-400 active:scale-[0.97]"
            >
              <Trash2 size={13} />
              Remove
            </button>
          </div>
        </div>
      </div>
    </motion.article>
  );
}
