import { motion } from "framer-motion";
import { Pencil, Play, Clock, Radio, RefreshCw } from "lucide-react";

export default function UnprocessedCard({
  article,
  onProcess,
  onEdit,
  isPublishing = false,
}) {
  const text = article?.content || "";
  const hasImage = Boolean(article?.image && article.image !== "");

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
      whileHover={{ y: -2 }}
      className="group overflow-hidden rounded-lg border border-zinc-800 bg-zinc-900 transition-colors hover:border-zinc-700"
    >
      {/* Image (fixed slot for consistent card height) */}

      <div className="relative h-40 w-full overflow-hidden bg-zinc-800">
        {hasImage ? (
          <>
            <img
              src={article.image}
              alt={"Article"}
              className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.02]"
            />
            <div className="absolute inset-0 bg-gradient-to-t from-black/50 to-transparent" />
          </>
        ) : (
          <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-zinc-800 to-zinc-900 text-[11px] text-zinc-500">
            No image
          </div>
        )}
      </div>

      <div className="p-4">
        {/* Metadata */}

        <div className="mb-2 flex items-center justify-between gap-3 text-xs text-zinc-500">
          <div className="flex min-w-0 items-center gap-1.5">
            <Radio size={13} />

            <span className="truncate">{article?.source || "Unknown source"}</span>
          </div>

          <div className="flex shrink-0 items-center gap-1.5">
            <Clock size={13} />
            <span>{formatDate(article?.postedAt)}</span>
          </div>
        </div>

        {/* AI editor badge (fixed-height row to keep cards aligned) */}

        <div className="mb-2 flex min-h-[1.25rem] flex-wrap items-center gap-1.5 text-[10px]">
          {article?.editorDecision && (
            <span
              className={`rounded px-1.5 py-0.5 font-medium ${
                article.editorDecision === "publish"
                  ? "bg-emerald-950 text-emerald-400"
                  : article.editorDecision === "review"
                    ? "bg-amber-950 text-amber-400"
                    : "bg-red-950 text-red-400"
              }`}
              title={(article.editorReasons || []).join(", ")}
            >
              AI: {article.editorDecision}
            </span>
          )}

          {article?.editorScore !== undefined && article?.editorScore !== null && (
            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-400">
              score {article.editorScore}
            </span>
          )}

          {article?.editorContentType && article.editorContentType !== "other" && (
            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-zinc-500">
              {article.editorContentType}
            </span>
          )}

          {article?.originalContent &&
            article?.content &&
            article.originalContent !== article.content && (
              <span className="rounded bg-blue-950 px-1.5 py-0.5 text-blue-300">
                AI edited
              </span>
            )}
        </div>

        {/* Title */}

        <h3 className="mb-2 line-clamp-2 min-h-[2.5rem] text-sm font-semibold leading-5 text-zinc-100">
          {article?.content || "Untitled article"}
        </h3>

        {/* Text Preview */}

        <p className="min-h-[3.75rem] whitespace-pre-line text-xs leading-5 text-zinc-400 line-clamp-3">
          {text || "No article text available."}
        </p>

        {/* Word Count */}

        <div className="mt-3 text-[11px] text-zinc-600">
          {text.trim() ? `${text.trim().split(/\s+/).length} words` : "No text"}
        </div>

        {/* Actions */}

        <div className="mt-4 flex gap-2 border-t border-zinc-800 pt-3">
          <button
            onClick={onProcess}
            disabled={isPublishing}
            className="flex flex-1 items-center justify-center gap-2 rounded-md bg-white px-3 py-2 text-xs font-medium text-black transition hover:bg-zinc-200 active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {isPublishing ? (
              <RefreshCw size={14} className="animate-spin" />
            ) : (
              <Play size={14} />
            )}
            {isPublishing ? "Publishing..." : "Publish"}
          </button>

          <button
            onClick={onEdit}
            className="flex items-center justify-center gap-2 rounded-md border border-zinc-700 bg-zinc-800 px-3 py-2 text-xs font-medium text-zinc-300 transition hover:bg-zinc-700 hover:text-white active:scale-[0.98]"
          >
            <Pencil size={14} />
            Edit
          </button>
        </div>
      </div>
    </motion.article>
  );
}
