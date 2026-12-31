// Sextant app/factory/factory.tsx · adapted 2026-12-27 · GPL-3.0-only
import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronDoubleRightIcon, ChevronDoubleLeftIcon } from '@heroicons/react/24/outline'

export function Factory({ sidebar, children, expanded, toggle }: {
  sidebar: ReactNode; children: ReactNode; expanded: boolean; toggle: () => void
}) {
  const [isResizing, setIsResizing] = useState(false);
  const [currentWidth, setCurrentWidth] = useState(332);
  const sidebarRef = useRef<HTMLDivElement>(null);

  // Handle mouse down on resize handle
  const handleMouseDown = useCallback((e: React.MouseEvent) => {
    e.preventDefault();
    setIsResizing(true);
  }, []);

  // Handle mouse move for resizing
  const handleMouseMove = useCallback((e: MouseEvent) => {
    if (!sidebarRef.current) return;

    const sidebarRect = sidebarRef.current.getBoundingClientRect();
    const newWidth = e.clientX - sidebarRect.left;

    const constrainedWidth = Math.min(Math.max(newWidth, 270), 450);
    setCurrentWidth(constrainedWidth);
  }, []);

  const handleMouseUp = useCallback(() => {
    setIsResizing(false);
  }, []);

  useEffect(() => {
    if (isResizing) {
      document.addEventListener('mousemove', handleMouseMove);
      document.addEventListener('mouseup', handleMouseUp);
      // Prevent text selection while resizing
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'col-resize';
    }

    return () => {
      document.removeEventListener('mousemove', handleMouseMove);
      document.removeEventListener('mouseup', handleMouseUp);
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
    };
  }, [isResizing, handleMouseMove, handleMouseUp]);


  const Chevron = expanded ? ChevronDoubleLeftIcon : ChevronDoubleRightIcon
  return <div className="factory flex flex-1 min-h-0 relative">
    {expanded && <button aria-label="关闭参数栏" className="drawer-mask" onClick={toggle} />}
    <aside className="factory-sidebar relative z-20 shrink-0 bg-zinc-950" data-expanded={expanded}
      style={{ width: expanded ? currentWidth : 0 }}>
      {expanded && <div ref={sidebarRef} className="h-full border-r border-gray-700">
        {sidebar}
        <div className="absolute inset-y-0 -right-1 w-2 cursor-col-resize max-md:hidden"
          onMouseDown={handleMouseDown} />
      </div>}
      <button className="sidebar-toggle" onClick={toggle} aria-label={expanded ? '收起参数栏' : '展开参数栏'}>
        <Chevron className="size-4" />
      </button>
    </aside>
    <main className="flex-1 min-w-0 relative flex flex-col">
      {children}
    </main>
  </div>
}
