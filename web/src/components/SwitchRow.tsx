import type { ReactNode } from 'react'
import { Switch } from '@base-ui/react/switch'

/**
 * A setting switched on or off: its name, one muted line under it, and the switch at the
 * row's end, named by the row's name. The name and the line wrap in a narrow window; the
 * switch keeps its size. A disabled switch is dimmed and can not be pressed.
 */
export function SwitchRow({
  id,
  label,
  line,
  checked,
  disabled = false,
  onCheckedChange,
}: {
  /** The label's id; the line's is `${id}-line`. */
  id: string
  label: string
  line: ReactNode
  checked: boolean
  disabled?: boolean
  onCheckedChange: (checked: boolean) => void
}) {
  return (
    <div className="flex min-h-11 items-center justify-between gap-3">
      <div className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span id={id} className="text-row font-medium wrap-break-word">
          {label}
        </span>
        <span id={`${id}-line`} className="text-meta text-ink-muted">
          {line}
        </span>
      </div>
      {/* The track is drawn small; what takes a press reaches 2.75rem each way (its
          `before`), as every target does. */}
      <Switch.Root
        aria-labelledby={id}
        aria-describedby={`${id}-line`}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(next) => onCheckedChange(next)}
        className="relative flex h-6 w-[2.6rem] shrink-0 cursor-pointer items-center rounded-full bg-rule p-[0.2rem] before:absolute before:top-1/2 before:left-1/2 before:size-11 before:-translate-1/2 data-checked:bg-ink data-disabled:cursor-default data-disabled:opacity-45"
      >
        <Switch.Thumb className="size-[1.1rem] rounded-full bg-paper transition-transform duration-150 ease-out data-checked:translate-x-[1.1rem] motion-reduce:transition-none" />
      </Switch.Root>
    </div>
  )
}
