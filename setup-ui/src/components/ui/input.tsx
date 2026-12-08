import * as React from "react";

import { cn } from "@/lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-ui="input"
      className={cn(
        "h-9 w-full min-w-0 rounded-md border border-input bg-card px-3 py-1 text-base text-foreground transition-[color,background-color,border-color] duration-150 selection:bg-primary selection:text-primary-foreground placeholder:text-muted-foreground hover:bg-muted/40 focus-visible:border-ring focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-55 aria-invalid:border-destructive dark:bg-background/60 dark:hover:bg-background/80 md:text-sm",
        className
      )}
      {...props}
    />
  );
}

export { Input };
