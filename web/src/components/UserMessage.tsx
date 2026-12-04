/** Your message: a bubble, right-aligned, its tail at your side. */
export function UserMessage({ text }: { text: string }) {
  return (
    <p className="max-w-[84%] self-end rounded-bubble rounded-br-tail bg-bubble px-4 py-3 text-message wrap-break-word whitespace-pre-wrap text-on-bubble wide:max-w-[78%]">
      {text}
    </p>
  )
}
