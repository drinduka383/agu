import * as React from "react";

import { RemovableBadge } from "@/components/RemovableBadge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

export interface ChipSelectOption {
  value: string;
  label: string;
}

interface ChipSelectFieldProps {
  items: string[];
  options: ChipSelectOption[];
  labelOf: (value: string) => string;
  minItems?: number;
  selectPlaceholder: string;
  selectAriaLabel: string;
  selectWidthClass?: string;
  onAdd: (value: string) => void;
  onRemove: (index: number) => void;
  customPlaceholder?: string;
  customAriaLabel?: string;
  customWidthClass?: string;
  customShowButton?: boolean;
  normalizeCustom?: (raw: string) => string;
  emptyOptionsNote?: string;
  trailing?: React.ReactNode;
}

export function ChipSelectField({
  items,
  options,
  labelOf,
  minItems = 0,
  selectPlaceholder,
  selectAriaLabel,
  selectWidthClass = "w-44",
  onAdd,
  onRemove,
  customPlaceholder,
  customAriaLabel,
  customWidthClass = "w-44",
  customShowButton = false,
  normalizeCustom = (raw) => raw.trim(),
  emptyOptionsNote,
  trailing,
}: ChipSelectFieldProps) {
  const [selectValue, setSelectValue] = React.useState("");
  const [draft, setDraft] = React.useState("");
  const remaining = options.filter((o) => !items.includes(o.value));

  const submitCustom = () => {
    const val = normalizeCustom(draft);
    if (!val || items.includes(val)) return;
    setDraft("");
    onAdd(val);
  };

  return (
    <>
      {items.length > 0 ? (
        <div className="flex flex-wrap gap-1.5">
          {items.map((item, idx) => (
            <RemovableBadge
              key={item}
              label={labelOf(item)}
              onRemove={items.length > minItems ? () => onRemove(idx) : undefined}
            />
          ))}
        </div>
      ) : null}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          {remaining.length > 0 ? (
            <Select
              value={selectValue}
              onValueChange={(val) => {
                setSelectValue("");
                onAdd(val);
              }}
            >
              <SelectTrigger className={selectWidthClass} aria-label={selectAriaLabel}>
                <SelectValue placeholder={selectPlaceholder} />
              </SelectTrigger>
              <SelectContent>
                {remaining.map((opt) => (
                  <SelectItem key={opt.value} value={opt.value}>
                    {opt.label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : emptyOptionsNote ? (
            <span className="text-xs text-muted-foreground">{emptyOptionsNote}</span>
          ) : null}

          {customPlaceholder ? (
            <>
              <Input
                aria-label={customAriaLabel || customPlaceholder}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    submitCustom();
                  }
                }}
                placeholder={customPlaceholder}
                className={customWidthClass}
              />
              {customShowButton && draft.trim() ? (
                <Button variant="outline" onClick={submitCustom}>
                  Add
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
        {trailing}
      </div>
    </>
  );
}
