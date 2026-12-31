import { useEffect, useState, type RefObject } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

/** Stay level with the viewport centre while remaining inside this PDF's bounds. */
export function PdfSideNavigation({ containerRef, pageNumber, pageCount, onChange }: {
  containerRef: RefObject<HTMLDivElement | null>;
  pageNumber: number;
  pageCount: number;
  onChange: (page: number) => void;
}) {
  const [top, setTop] = useState<number | null>(null);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    let frame = 0;
    const measure = () => {
      const bounds = container.getBoundingClientRect();
      // Leave room for the 44px buttons even for a short landscape page.
      setTop(Math.max(22, Math.min(bounds.height - 22, window.innerHeight / 2 - bounds.top)));
    };
    const schedule = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(measure);
    };
    measure();
    const observer = new ResizeObserver(schedule);
    observer.observe(container);
    // Capture nested scrolling as well as scrolling the window itself.
    window.addEventListener('scroll', schedule, true);
    window.addEventListener('resize', schedule);
    return () => {
      cancelAnimationFrame(frame);
      observer.disconnect();
      window.removeEventListener('scroll', schedule, true);
      window.removeEventListener('resize', schedule);
    };
  }, [containerRef]);

  const buttonClass = 'pointer-events-auto grid h-11 w-11 shrink-0 place-items-center rounded-full border border-background-300 bg-white text-foreground-800 shadow-md hover:bg-background-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary-600 focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-40';

  return <nav aria-label="PDF pages" dir="ltr"
    className="pointer-events-none absolute inset-x-1 z-30 flex -translate-y-1/2 justify-between"
    style={{ top: top ?? '50%' }}>
    <button type="button" aria-label="Previous page" title="Previous page" disabled={pageNumber <= 1}
      className={buttonClass} onClick={() => onChange(Math.max(1, pageNumber - 1))}>
      <ChevronLeft aria-hidden="true" className="h-6 w-6" />
    </button>
    <button type="button" aria-label="Next page" title="Next page" disabled={pageNumber >= pageCount}
      className={buttonClass} onClick={() => onChange(Math.min(pageCount, pageNumber + 1))}>
      <ChevronRight aria-hidden="true" className="h-6 w-6" />
    </button>
  </nav>;
}
