import { motion } from "framer-motion";
import { ExternalLink, Clock, Radio, CheckCircle2 } from "lucide-react";

export default function ProcessedCard({ article, onOpen, viewLanguage = "Amh" }) {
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

  const displayText =
    (viewLanguage === "En" ? article?.textEn : article?.textAm) ||
    article?.textAm ||
    article?.textEn ||
    article?.originalText ||
    article?.summarizedText ||
    "Untitled article";

  const title = article?.summarizedText || displayText;

  return (
    <motion.article
      layout
      whileHover={{ y: -2 }}
      className="group overflow-hidden rounded-lg border border-zinc-800 bg-zinc-900 transition-colors hover:border-zinc-700"
    >
      {/* Image */}

      {article?.headerImage && (
        <div className="relative h-32 w-full overflow-hidden bg-zinc-800">
          <img
            src={article.headerImage}
            alt={title || "Processed article"}
            className="h-full w-full object-cover transition-transform duration-300 group-hover:scale-[1.03]"
          />

          {/* Processed indicator */}

          <div className="absolute right-2 top-2 flex items-center gap-1.5 rounded-full bg-black/70 px-2 py-1 text-[10px] text-zinc-300 backdrop-blur-sm">
            <CheckCircle2 size={12} className="text-emerald-400" />
            Processed
          </div>
        </div>
      )}

      <div className="p-3.5">
        {/* Status if there is no image */}

        {!article?.headerImage && (
          <div className="mb-2 flex items-center gap-1.5 text-[10px] text-emerald-400">
            <CheckCircle2 size={12} />
            Processed
          </div>
        )}

        {/* Title */}

        <h3 className="line-clamp-2 text-sm font-medium leading-5 text-zinc-100">
          {title}
        </h3>

        <p className="mt-2 line-clamp-3 text-[11px] leading-5 text-zinc-400">
          {displayText}
        </p>

        {/* Metadata */}

        <div className="mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[10px] text-zinc-500">
          <span className="flex min-w-0 items-center gap-1.5">
            <Radio size={11} />
            <span className="truncate">
              {article?.channelSource || article?.source || "Unknown source"}
            </span>
          </span>

          <span className="flex items-center gap-1.5">
            <Clock size={11} />
            {formatDate(article?.postedAt)}
          </span>

          <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] text-zinc-400">
            {viewLanguage === "En" ? "EN" : "AM"}
          </span>
        </div>

        {/* Optional category */}

        {article?.category && (
          <div className="mt-2">
            <span className="inline-flex rounded-md bg-zinc-800 px-2 py-1 text-[10px] text-zinc-400">
              {article.category}
            </span>
          </div>
        )}

        {/* Open */}

        <button
          onClick={onOpen}
          className="mt-3 flex w-full items-center justify-center gap-2 rounded-md border border-zinc-700 bg-zinc-800 px-3 py-2 text-xs font-medium text-zinc-300 transition hover:bg-zinc-700 hover:text-white active:scale-[0.98]"
        >
          <ExternalLink size={13} />
          Open Article
        </button>
      </div>
    </motion.article>
  );
}
