/** A token count in the unit the language counts in: 25.9M, or 2587 万 with 10,000s. */
export function tokenCount(count: number, tenThousand = ""): string {
  const short = (value: number) => String(value < 10 ? Math.round(value * 10) / 10 : Math.round(value));
  if (tenThousand) return count < 10_000 ? String(count) : `${short(count / 10_000)} ${tenThousand}`;
  return count < 1000 ? String(count) : count < 1_000_000 ? `${short(count / 1000)}K` : `${(count / 1_000_000).toFixed(1)}M`;
}

/** Bytes as whole megabytes, the unit download sizes are shown in. */
export function megabytes(bytes: number): string {
  return `${Math.round(bytes / 1_000_000)} MB`;
}
