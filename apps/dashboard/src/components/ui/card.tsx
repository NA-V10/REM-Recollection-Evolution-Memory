import { cn } from "@/lib/format";

interface Props extends Omit<React.ComponentProps<"section">, "title"> {
  title?: React.ReactNode;
  description?: React.ReactNode;
  action?: React.ReactNode;
}

export function Card({ title, description, action, className, children, ...props }: Props) {
  return (
    <section className={cn("min-w-0 rounded-lg border border-line bg-surface p-4", className)} {...props}>
      {(title || action) && (
        <header className="mb-3 flex items-start justify-between gap-3">
          <div>
            <h2 className="font-medium">{title}</h2>
            {description && <p className="mt-0.5 text-xs text-muted">{description}</p>}
          </div>
          {action}
        </header>
      )}
      {children}
    </section>
  );
}
