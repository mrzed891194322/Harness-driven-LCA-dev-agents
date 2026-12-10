export type ResultFile = {
  path: string;
  kind: "markdown" | "json" | "jsonl" | "text" | "too-large";
  size: number;
  text: string;
};
