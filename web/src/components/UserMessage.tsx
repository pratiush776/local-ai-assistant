/** Your message: an ink bubble, right-aligned, its tail at your side. */
export function UserMessage({ text }: { text: string }) {
  return (
    <p className="max-w-[84%] self-end rounded-bubble rounded-br-tail bg-ink px-4 py-3 text-message break-words whitespace-pre-wrap text-paper md:max-w-[78%]">
      {text}
    </p>
  )
}
