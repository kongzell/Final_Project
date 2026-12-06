import { useEffect, useLayoutEffect, useRef, useState } from "react"
import type { ReactNode } from "react"
import { createPortal } from "react-dom"
import "./Menu.css"

type Props = {
  /** ปุ่มที่กดแล้วเปิดเมนู */
  trigger: (open: boolean) => ReactNode
  children: (close: () => void) => ReactNode
  align?: "left" | "right"
  title?: string
}

/** ระยะห่างจากขอบจอ และจากปุ่มที่กด */
const EDGE = 8
const GAP = 6

/** dropdown เล็ก ๆ ที่ปิดเองเมื่อคลิกนอกเมนูหรือกด Esc
 *
 * เมนูถูกวาดไว้ที่ body (portal) แล้ววางตำแหน่งแบบ fixed ตามปุ่ม
 * เพราะคอลัมน์บอร์ดและแถบข้างตั้ง overflow ไว้ ถ้าวาดในที่เดิมเมนูจะโดนตัดขอบ
 * ถ้าล้นขอบขวา/ล่างของจอ จะเลื่อนเข้ามาหรือกางขึ้นด้านบนแทน
 */
export function Menu({ trigger, children, align = "left", title }: Props) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<{ top: number; left: number } | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  const popRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const onPointer = (e: MouseEvent) => {
      const target = e.target as Node
      if (ref.current?.contains(target) || popRef.current?.contains(target)) return
      setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false)
    }
    document.addEventListener("mousedown", onPointer)
    document.addEventListener("keydown", onKey)
    return () => {
      document.removeEventListener("mousedown", onPointer)
      document.removeEventListener("keydown", onKey)
    }
  }, [open])

  useLayoutEffect(() => {
    if (!open) {
      setPos(null)
      return
    }
    const place = () => {
      const btn = ref.current?.getBoundingClientRect()
      const pop = popRef.current
      if (!btn || !pop) return
      const w = pop.offsetWidth
      const h = pop.offsetHeight
      const vw = document.documentElement.clientWidth
      const vh = document.documentElement.clientHeight

      let left = align === "right" ? btn.right - w : btn.left
      left = Math.max(EDGE, Math.min(left, vw - w - EDGE))

      let top = btn.bottom + GAP
      // ล้นขอบล่างและด้านบนมีที่พอ → กางขึ้นแทน
      if (top + h > vh - EDGE && btn.top - GAP - h >= EDGE) top = btn.top - GAP - h

      setPos({ top, left })
    }
    place()
    window.addEventListener("resize", place)
    window.addEventListener("scroll", place, true) // true = จับการเลื่อนของคอลัมน์ด้วย
    return () => {
      window.removeEventListener("resize", place)
      window.removeEventListener("scroll", place, true)
    }
  }, [open, align])

  return (
    <div className={`menu-wrap${open ? " is-open" : ""}`} ref={ref}>
      <button
        type="button"
        className="menu-trigger"
        title={title}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={(e) => {
          e.stopPropagation()
          setOpen((v) => !v)
        }}
      >
        {trigger(open)}
      </button>
      {open &&
        createPortal(
          <div
            ref={popRef}
            className="menu-pop"
            role="menu"
            // รอบแรกยังไม่รู้ขนาดเมนู ซ่อนไว้ก่อนวัด จะได้ไม่กระพริบที่มุมจอ
            style={pos ? { top: pos.top, left: pos.left } : { top: 0, left: 0, visibility: "hidden" }}
          >
            {children(() => setOpen(false))}
          </div>,
          document.body,
        )}
    </div>
  )
}

export function MenuItem({
  children,
  onClick,
  active,
  danger,
}: {
  children: ReactNode
  onClick?: () => void
  active?: boolean
  danger?: boolean
}) {
  return (
    <button
      type="button"
      role="menuitem"
      className={`menu-item${active ? " is-active" : ""}${danger ? " is-danger" : ""}`}
      onClick={onClick}
    >
      {children}
    </button>
  )
}

export function MenuLabel({ children }: { children: ReactNode }) {
  return <div className="menu-label">{children}</div>
}
