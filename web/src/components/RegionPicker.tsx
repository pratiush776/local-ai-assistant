import { useRef, useState, type PointerEvent } from 'react'
import { Dialog } from '@base-ui/react/dialog'
import type { TrayPicture } from '../core/tray'
import type { EditRegion } from '../core/types'

type Point = [number, number]
const clamp = (n: number) => Math.max(0, Math.min(1, n))

function position(event: PointerEvent): Point {
  const rect = event.currentTarget.getBoundingClientRect()
  return [clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)]
}

export function Selection({ region }: { region: EditRegion }) {
  const [x, y, right, bottom] = region
  return (
    <span
      aria-hidden="true"
      className="pointer-events-none absolute border-2 border-on-bubble shadow-[0_0_0_100vmax] shadow-bubble/45"
      style={{
        left: `${x * 100}%`, top: `${y * 100}%`,
        width: `${(right - x) * 100}%`, height: `${(bottom - y) * 100}%`,
      }}
    />
  )
}

/** A selection always uses the displayed image's coordinates, including on a rotated phone photo. */
export function RegionPicker({ source, onSelect }: {
  source: TrayPicture
  onSelect: (region?: EditRegion) => void
}) {
  const start = useRef<Point | null>(null)
  const [box, setBox] = useState(source.region)
  const valid = box && box[2] > box[0] && box[3] > box[1]
  const apply = useRef(false)
  function draw(event: PointerEvent) {
    if (!start.current || !event.isPrimary) return
    const [x, y] = start.current
    const [r, b] = position(event)
    setBox([Math.min(x, r), Math.min(y, b), Math.max(x, r), Math.max(y, b)])
  }
  return (
    <Dialog.Root
      onOpenChange={open => {
        if (open) {
          apply.current = false
          setBox(source.region)
        }
      }}
      onOpenChangeComplete={open => {
        if (!open && apply.current) onSelect(box)
      }}
    >
      <Dialog.Trigger
        disabled={source.state === 'failed'}
        className="min-h-11 cursor-pointer font-semibold pointer-fine:hover:text-ink"
      >
        {source.region ? 'Change area' : 'Select area'}
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 bg-bone/80" />
        <Dialog.Popup
          finalFocus={() => !apply.current}
          className="fixed top-1/2 left-1/2 flex max-h-[95dvh] w-[min(95vw,52rem)] -translate-x-1/2 -translate-y-1/2 flex-col gap-3 overflow-auto rounded-panel border border-rule bg-paper p-4"
        >
          <Dialog.Title className="font-display text-title">Select an area to edit</Dialog.Title>
          <Dialog.Description className="text-meta text-ink-muted">
            Drag over the part of the picture you want to change.
          </Dialog.Description>
          <div
            className="relative shrink-0 cursor-crosshair touch-none self-center overflow-hidden rounded-row select-none"
            onPointerDown={event => {
              if (event.button !== 0 || !event.isPrimary) return
              event.currentTarget.setPointerCapture(event.pointerId)
              start.current = position(event)
              draw(event)
            }}
            onPointerMove={draw}
            onPointerUp={event => {
              if (!event.isPrimary) return
              draw(event)
              start.current = null
            }}
            onPointerCancel={() => {
              start.current = null
              setBox(source.region)
            }}
          >
            <img
              className="pointer-events-none block h-auto max-h-[54dvh] w-auto max-w-[min(95vw-2.25rem,49.75rem)]"
              draggable={false}
              src={source.url}
              alt="Picture to edit"
            />
            {valid && <Selection region={box} />}
          </div>
          <details className="text-meta text-ink-muted">
            <summary className="cursor-pointer">Adjust edges by percentage</summary>
            <div className="grid grid-cols-2 gap-2 py-2 sm:grid-cols-4">
              {['Left', 'Top', 'Right', 'Bottom'].map((label, index) => (
                <label key={label} className="flex flex-col gap-1">
                  {label}
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={Math.round((box?.[index] ?? (index < 2 ? 0 : 1)) * 100)}
                    onChange={event => {
                      const updated: EditRegion = box ? [...box] : [0, 0, 1, 1]
                      updated[index] = Number(event.target.value) / 100
                      setBox(updated)
                    }}
                    className="w-full accent-ink"
                  />
                </label>
              ))}
            </div>
          </details>
          <div className="flex flex-wrap items-center justify-end gap-3 text-meta font-semibold">
            {source.region && (
              <Dialog.Close
                className="me-auto min-h-11 cursor-pointer text-ink-muted"
                onClick={() => {
                  setBox(undefined)
                  apply.current = true
                }}
              >
                Whole picture
              </Dialog.Close>
            )}
            <Dialog.Close className="min-h-11 cursor-pointer">Cancel</Dialog.Close>
            <Dialog.Close
              className="min-h-11 cursor-pointer rounded-full bg-ink px-4 text-paper disabled:cursor-default disabled:opacity-40"
              disabled={!valid}
              onClick={() => { apply.current = true }}
            >
              Use area
            </Dialog.Close>
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
