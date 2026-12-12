import { words } from "@/lib/format";
import type { Estimate } from "@/lib/types";

interface Props {
  title: string;
  hint: string;
  rows: { name: string; estimate?: Estimate }[];
  format: (value: number) => string;
  /** Fixed axis maximum, such as 1 for rates. */
  max?: number;
}

/** Mean and 95 % interval per configuration, on one shared axis that includes zero. */
export function IntervalPlot({ title, hint, rows, format, max }: Props) {
  const values = rows.flatMap((r) => (r.estimate ? [r.estimate.ci_low, r.estimate.ci_high] : []));
  const low = Math.min(0, ...values);
  const high = max ?? Math.max(...values, 0.001);
  const at = (v: number) => ((v - low) / (high - low)) * 100;
  return (
    <figure>
      <figcaption className="mb-2">
        <span className="font-medium">{title}</span>
        <span className="block text-xs text-muted">{hint}</span>
      </figcaption>
      <table className="w-full table-fixed text-sm">
        <tbody>
          {rows.map(({ name, estimate: e }) => (
            <tr key={name}>
              <th scope="row" className="w-36 truncate py-1 text-left font-normal" title={words(name)}>
                {words(name)}
              </th>
              <td className="px-2">
                {e && (
                  <div
                    className="relative h-5"
                    title={`${words(name)}: ${format(e.mean)}, 95 % interval ${format(e.ci_low)} to ${format(e.ci_high)}, n = ${e.n}`}
                  >
                    <div className="absolute inset-x-0 top-1/2 h-px bg-line" />
                    <div
                      className="absolute top-1/2 h-0.5 -translate-y-1/2 bg-accent"
                      style={{ left: `${at(e.ci_low)}%`, width: `${at(e.ci_high) - at(e.ci_low)}%` }}
                    />
                    <div
                      className="absolute top-1/2 size-2.5 -translate-1/2 rounded-full bg-accent ring-2 ring-surface"
                      style={{ left: `${at(e.mean)}%` }}
                    />
                  </div>
                )}
              </td>
              <td className="w-20 text-right tabular-nums">{e ? format(e.mean) : "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}
