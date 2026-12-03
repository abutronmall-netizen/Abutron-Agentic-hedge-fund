import { useEffect, type ReactNode } from 'react'
import { X } from 'lucide-react'

export function Modal({ children, onClose, className = '', label, closeDisabled = false }: { children: ReactNode; onClose: () => void; className?: string; label: string; closeDisabled?: boolean }) {
  useEffect(() => {
    const handler = (event: KeyboardEvent) => { if (event.key === 'Escape' && !closeDisabled) onClose() }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [onClose, closeDisabled])
  return <div className="modal-layer" role="presentation"><button className="modal-backdrop" onClick={closeDisabled ? undefined : onClose} aria-label="Close dialog" /><section className={`modal ${className}`} role="dialog" aria-modal="true" aria-label={label}><button className="icon-btn modal-close" onClick={onClose} disabled={closeDisabled} aria-label="Close"><X size={18} /></button>{children}</section></div>
}
