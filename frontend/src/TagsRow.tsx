/** User tags and detection tags, one row (C6b). A detection tag whose text is
 * already a user tag is omitted so the same word is not shown twice. Edit
 * mode passes the detection list alone (`tags=[]`), so removing the user tag
 * still leaves the detection tag visible and read-only.
 */
export default function TagsRow({
  tags,
  aiTags,
  limit,
}: {
  tags: string[];
  aiTags: string[];
  limit?: number;
}) {
  const userTexts = new Set(tags.map((text) => text.trim().toLowerCase()));
  const all = [
    ...tags.map((text) => ({ text, ai: false })),
    ...aiTags
      .filter((text) => !userTexts.has(text.trim().toLowerCase()))
      .map((text) => ({ text, ai: true })),
  ];
  if (all.length === 0) return null;
  const shown = limit ? all.slice(0, limit) : all;

  return (
    <div className="tags-row">
      {shown.map((t) => (
        <span key={`${t.ai ? "ai" : "user"}:${t.text}`} className="tag-pill">
          {t.text}
        </span>
      ))}
    </div>
  );
}
