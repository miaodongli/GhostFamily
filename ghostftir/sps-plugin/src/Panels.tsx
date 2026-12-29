import { useEffect, useRef, type ReactNode } from 'react'
import { X } from '@phosphor-icons/react'
export function Dialog({
  close,
  title,
  locked = false,
  children,
}: {
  close: () => void
  title: string
  locked?: boolean
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = ref.current!
    node.showModal()
    return () => node.close()
  }, [])
  return (
    <dialog
      ref={ref}
      className="sheet"
      onCancel={(e) => {
        e.preventDefault()
        if (!locked) close()
      }}
      aria-label={title}
      onClick={(e) => {
        if (!locked && e.target === e.currentTarget) close()
      }}
    >
      <div className="sheetBody">
        <div className="bar">
          <h2>{title}</h2>
          <div className="grow" />
          <button className="icon" aria-label="关闭" disabled={locked} onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}
