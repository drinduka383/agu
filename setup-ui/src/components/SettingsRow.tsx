import * as React from "react";

import { cn } from "@/lib/utils";

interface SettingsRowProps {
  title: string;
  description?: string;
  control?: React.ReactNode;
  children?: React.ReactNode;
  htmlFor?: string;
  className?: string;
}

export function SettingsRow({
  title,
  description,
  control,
  children,
  htmlFor,
  className,
}: SettingsRowProps) {
  return (
    <div className={cn("px-5 py-4", className)}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between sm:gap-6">
        <div className="min-w-0 flex-1 space-y-0.5">
          {htmlFor ? (
            <label
              htmlFor={htmlFor}
              className="block text-sm leading-5 font-medium text-foreground"
            >
              {title}
            </label>
          ) : (
            <div className="text-sm leading-5 font-medium text-foreground">
              {title}
            </div>
          )}
          {description ? (
            <p className="text-[13px] leading-5 text-muted-foreground">
              {description}
            </p>
          ) : null}
        </div>
        {control ? (
          <div className="flex shrink-0 items-center gap-2">{control}</div>
        ) : null}
      </div>
      {children ? <div className="mt-3.5 space-y-3">{children}</div> : null}
    </div>
  );
}
