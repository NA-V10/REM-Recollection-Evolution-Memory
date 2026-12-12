import { cn } from "@/lib/format";

const field =
  "h-8 rounded-md border border-line bg-page px-2 text-sm text-ink placeholder:text-muted disabled:opacity-50";

export function Input({ className, ...props }: React.ComponentProps<"input">) {
  return <input className={cn(field, className)} {...props} />;
}

interface SelectProps extends React.ComponentProps<"select"> {
  options: { value: string; label: string }[];
}

export function Select({ className, options, ...props }: SelectProps) {
  return (
    <select className={cn(field, "pr-7", className)} {...props}>
      {options.map((o) => (
        <option key={o.value} value={o.value}>
          {o.label}
        </option>
      ))}
    </select>
  );
}
