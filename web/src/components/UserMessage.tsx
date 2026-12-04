interface Props {
  text: string
  /** Just sent: it rises a little into place as it fades in. */
  arriving?: boolean
}

/** Your message: a bubble, right-aligned, its tail at your side. */
export function UserMessage({ text, arriving = false }: Props) {
  return (
    <p
      className={`max-w-[84%] self-end rounded-bubble rounded-br-tail bg-bubble px-4 py-3 text-message wrap-break-word whitespace-pre-wrap text-on-bubble wide:max-w-[78%] ${
        arriving
          ? 'transition-[opacity,translate] duration-(--motion-base) ease-out starting:translate-y-2 starting:opacity-0'
          : ''
      }`}
    >
      {text}
    </p>
  )
}
