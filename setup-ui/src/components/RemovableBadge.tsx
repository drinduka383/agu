import { X } from "lucide-react";

import { Badge } from "@/components/ui/badge";

interface RemovableBadgeProps {
  label: string;
  onRemove?: () => void;
}

export function RemovableBadge({ label, onRemove }: RemovableBadgeProps) {
  return (
    <Badge
      variant="secondary"
      className={
        onRemove
          ? "h-7 gap-1 rounded-md py-0 pr-1 pl-2.5 text-[13px] leading-none font-normal"
          : "h-7 rounded-md px-2.5 py-0 text-[13px] leading-none font-normal"
      }
    >
      <span className="leading-none">{label}</span>
      {onRemove ? (
        <button
          type="button"
          onClick={onRemove}
          aria-label={`Remove ${label}`}
          className="inline-flex size-5 shrink-0 cursor-pointer items-center justify-center rounded-sm text-muted-foreground transition-[color,background-color] duration-150 hover:bg-foreground/10 hover:text-foreground focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
        >
          <X className="size-3" aria-hidden="true" />
        </button>
      ) : null}
    </Badge>
  );
}
