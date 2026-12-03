import { useId } from 'react'

export function Brand({ compact = false }: { compact?: boolean }) {
  const id = useId()
  return (
    <div className={`brand ${compact ? 'brand--compact' : ''}`} aria-label="Abutron Research OS">
      <svg className="brand__mark" viewBox="0 0 36 36" fill="none" aria-hidden="true">
        <defs>
          <linearGradient id={id} x1="7" y1="5" x2="29" y2="32" gradientUnits="userSpaceOnUse">
            <stop stopColor="#E0F8B7" />
            <stop offset="1" stopColor="#9CCF73" />
          </linearGradient>
        </defs>
        <path d="M18 3L32 30H24.8L18 16.4L11.2 30H4L18 3Z" fill={`url(#${id})`} />
        <path d="M18 21L22.3 30H13.7L18 21Z" fill="#151A17" />
      </svg>
      {!compact && <div><strong>ABUTRON</strong><span>RESEARCH OS</span></div>}
    </div>
  )
}
