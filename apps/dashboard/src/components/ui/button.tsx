import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

import { cn } from "@/lib/format";

const styles = cva(
  "inline-flex items-center justify-center gap-1.5 rounded-md text-sm font-medium transition-colors disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4",
  {
    variants: {
      variant: {
        primary: "bg-ink text-page hover:bg-ink/85",
        outline: "border border-line bg-transparent hover:bg-raised",
        ghost: "hover:bg-raised",
      },
      size: { default: "h-8 px-3", small: "h-7 px-2 text-xs", icon: "size-8" },
    },
    defaultVariants: { variant: "outline", size: "default" },
  },
);

type Props = React.ComponentProps<"button"> & VariantProps<typeof styles> & { asChild?: boolean };

export function Button({ className, variant, size, asChild, ...props }: Props) {
  const Component = asChild ? Slot : "button";
  return <Component type={asChild ? undefined : "button"} className={cn(styles({ variant, size }), className)} {...props} />;
}
