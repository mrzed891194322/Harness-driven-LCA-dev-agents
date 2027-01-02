"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Bot, Boxes, FolderOpen, LogIn } from "lucide-react";
import { contactNames, type NodeSpec, type Plan } from "../../lib/workspace";
import { useText } from "../workspace";
import "./agent-topology.css";

type Point = { x: number; y: number };
type Cubic = [Point, Point, Point, Point];
type Side = "left" | "right" | "top" | "bottom";
type Rect = { left: number; right: number; top: number; bottom: number };

const normals: Record<Side, Point> = {
  left: { x: -1, y: 0 },
  right: { x: 1, y: 0 },
  top: { x: 0, y: -1 },
  bottom: { x: 0, y: 1 },
};
const distance = (a: Point, b: Point) => Math.hypot(b.x - a.x, b.y - a.y);
const move = (p: Point, d: Point, amount: number): Point => ({ x: p.x + d.x * amount, y: p.y + d.y * amount });

function line(a: Point, b: Point): Cubic {
  return [
    a,
    { x: a.x + (b.x - a.x) / 3, y: a.y + (b.y - a.y) / 3 },
    { x: a.x + 2 * (b.x - a.x) / 3, y: a.y + 2 * (b.y - a.y) / 3 },
    b,
  ];
}

function rounded(raw: Point[], radius = 48): Cubic[] {
  const points: Point[] = [];
  for (const point of raw) {
    if (points.length && distance(points[points.length - 1], point) < .01) continue;
    points.push(point);
    while (points.length >= 3) {
      const [a, b, c] = points.slice(-3);
      const cross = (b.x - a.x) * (c.y - b.y) - (b.y - a.y) * (c.x - b.x);
      const dot = (b.x - a.x) * (c.x - b.x) + (b.y - a.y) * (c.y - b.y);
      if (Math.abs(cross) > .01 || dot < 0) break;
      points.splice(points.length - 2, 1);
    }
  }
  if (points.length < 2) return [];
  const result: Cubic[] = [];
  let current = points[0];
  for (let i = 1; i < points.length - 1; i++) {
    const prev = points[i - 1], corner = points[i], next = points[i + 1];
    const beforeLength = distance(prev, corner), afterLength = distance(corner, next);
    const r = Math.min(radius, beforeLength / 2, afterLength / 2);
    const before = move(corner, { x: (prev.x - corner.x) / beforeLength, y: (prev.y - corner.y) / beforeLength }, r);
    const after = move(corner, { x: (next.x - corner.x) / afterLength, y: (next.y - corner.y) / afterLength }, r);
    if (distance(current, before) > .01) result.push(line(current, before));
    result.push([
      before,
      { x: before.x + 2 * (corner.x - before.x) / 3, y: before.y + 2 * (corner.y - before.y) / 3 },
      { x: after.x + 2 * (corner.x - after.x) / 3, y: after.y + 2 * (corner.y - after.y) / 3 },
      after,
    ]);
    current = after;
  }
  const end = points[points.length - 1];
  if (distance(current, end) > .01) result.push(line(current, end));
  return result;
}

function cubicAt([a, b, c, d]: Cubic, t: number): Point {
  const u = 1 - t;
  return {
    x: u * u * u * a.x + 3 * u * u * t * b.x + 3 * u * t * t * c.x + t * t * t * d.x,
    y: u * u * u * a.y + 3 * u * u * t * b.y + 3 * u * t * t * c.y + t * t * t * d.y,
  };
}
type Selection = { node: string; agent?: string } | null;

function boundary(center: Point, toward: Point, width: number, height: number, gap: number): Point {
  const dx = toward.x - center.x;
  const dy = toward.y - center.y;
  const x = dx === 0 ? Infinity : (width / 2 + gap) / Math.abs(dx);
  const y = dy === 0 ? Infinity : (height / 2 + gap) / Math.abs(dy);
  const scale = Math.min(x, y, 1);
  return { x: center.x + dx * scale, y: center.y + dy * scale };
}

function truncate(value: string, width: number, size: number) {
  const measure = (char: string) => /[^\x00-\x7F]/.test(char) ? size : /[il.,' ]/.test(char) ? size * .3 : size * .55;
  const chars = Array.from(value);
  if (chars.reduce((sum, char) => sum + measure(char), 0) <= width) return value;
  let result = "";
  let used = size * .6;
  for (const char of chars) {
    if (used + measure(char) > width) break;
    result += char;
    used += measure(char);
  }
  return result + "…";
}

type Props = {
  nodes: NodeSpec[];
  plan: Plan;
  defaultModel?: string;
  selection: Selection;
  onSelect: (selection: { node: string; agent?: string }) => void;
};

const HEADER = 40;

export function AgentTopology({ nodes, plan, defaultModel, selection, onSelect }: Props) {
  const t = useText();
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ width: 800, height: 500 });
  const uid = useId().replace(/[^a-zA-Z0-9_-]/g, "");

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const measure = () => {
      const { width, height } = element.getBoundingClientRect();
      if (width > 0 && height > 0) setSize(prev =>
        Math.abs(prev.width - width) < 1 && Math.abs(prev.height - height) < 1 ? prev : { width, height });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const { width, height } = size;
  const multiple = nodes.length > 1;
  const terminalWidth = multiple ? Math.min(84, width * .11) : Math.min(112, width * .15);
  const terminalHeight = 88;
  const gap = multiple ? 20 : 32;
  const weights = nodes.map(node => Object.keys(node.agents).length === 1 ? .62 : 1.38);
  const totalWeight = weights.reduce((sum, value) => sum + value, 0) || 1;
  const available = Math.max(1, width - 2 * terminalWidth - gap * (nodes.length + 1));
  let left = terminalWidth + gap;

  const groups = nodes.map((node, index) => {
    const groupWidth = available * weights[index] / totalWeight;
    const x = left;
    left += groupWidth + gap;
    const innerWidth = Math.max(1, groupWidth - 2);
    const innerHeight = Math.max(1, height - HEADER - 2);
    const names = Object.keys(node.agents);
    if (node.entry && names.includes(node.entry)) {
      names.splice(names.indexOf(node.entry), 1);
      names.unshift(node.entry);
    }
    const agentWidth = Math.min(names.length > 5 ? 132 : 164,
      Math.max(72, innerWidth * (names.length === 1 ? .8 : names.length <= 3 ? .32 : .28)));
    const agentHeight = Math.min(64, Math.max(42, innerHeight * (names.length > 5 ? .14 : .2)));
    const positions = new Map<string, Point>();
    names.forEach((name, i) => {
      if (names.length === 1) {
        positions.set(name, { x: innerWidth / 2, y: innerHeight / 2 });
        return;
      }
      const angle = -Math.PI / 2 + i * 2 * Math.PI / names.length;
      const rx = Math.max(0, (innerWidth - agentWidth) / 2 - Math.min(36, innerWidth * .06));
      const ry = Math.max(0, (innerHeight - agentHeight) / 2 - Math.min(48, innerHeight * .1));
      positions.set(name, {
        x: innerWidth / 2 + Math.cos(angle) * rx,
        y: innerHeight / 2 + Math.sin(angle) * ry,
      });
    });
    const entry = node.entry || names[0];
    const submitter = node.delivery?.by;
    const absolute = (name: string | undefined): Point | undefined => {
      const point = name ? positions.get(name) : undefined;
      return point ? { x: x + 1 + point.x, y: HEADER + 1 + point.y } : undefined;
    };
    return { node, index, x, width: groupWidth, innerWidth, innerHeight, names, agentWidth, agentHeight,
      positions, entry, submitter, absolute };
  });

  const first = groups[0];
  const last = groups[groups.length - 1];
  const firstPoint = first?.absolute(first.entry);
  const lastPoint = last?.absolute(last.submitter);
  const inputPoint = { x: terminalWidth / 2, y: height / 2 };
  const outputPoint = { x: width - terminalWidth / 2, y: height / 2 };

  type Group = typeof groups[number];
  type End = { point: Point; group?: Group; agent?: string };
  type Port = { point: Point; direction: Point; side: Side; penalty: number };

  const agentEnd = (group: Group, agent: string | undefined, point: Point): End => ({ group, agent, point });

  function route(start: End, end: End): string {
    const ports = (terminal: End, incoming: boolean): Port[] => {
      const { group, agent } = terminal;
      if (!group || !agent) return [{ point: terminal.point, direction: { x: 1, y: 0 }, side: incoming ? "left" : "right", penalty: 0 }];
      const center = group.absolute(agent)!;
      return (["left", "right", "top", "bottom"] as Side[]).map(side => {
        const normal = normals[side];
        const clearance = incoming ? 4 : 0;
        const point = {
          x: center.x + normal.x * (group.agentWidth / 2 + clearance),
          y: center.y + normal.y * (group.agentHeight / 2 + clearance),
        };
        const preferred = incoming ? "left" : "right";
        const opposite = incoming ? "right" : "left";
        return {
          point,
          direction: incoming ? { x: -normal.x, y: -normal.y } : normal,
          side,
          penalty: side === preferred ? 0 : side === opposite ? 240 : 70,
        };
      });
    };
    const starts = ports(start, false);
    const ends = ports(end, true);

    const obstacles: Rect[] = [];
    for (const group of groups) {
      obstacles.push({ left: group.x, right: group.x + group.width, top: 0, bottom: HEADER + 1 });
      for (const name of group.names) {
        const center = group.absolute(name)!;
        const own = (start.group === group && start.agent === name) || (end.group === group && end.agent === name);
        const padding = own ? -1 : 6;
        obstacles.push({
          left: center.x - group.agentWidth / 2 - padding,
          right: center.x + group.agentWidth / 2 + padding,
          top: center.y - group.agentHeight / 2 - padding,
          bottom: center.y + group.agentHeight / 2 + padding,
        });
      }
    }

    let best: { curves: Cubic[]; score: number } | undefined;
    function consider(curves: Cubic[], penalty: number) {
      if (!curves.length) return;
      let length = 0;
      let collisions = 0;
      let previous = curves[0][0];
      for (const curve of curves) {
        const approximate = distance(curve[0], curve[1]) + distance(curve[1], curve[2]) + distance(curve[2], curve[3]);
        const steps = Math.max(4, Math.ceil(approximate / 6));
        for (let i = 1; i <= steps; i++) {
          const p = cubicAt(curve, i / steps);
          length += distance(previous, p);
          previous = p;
          if (p.x < 0 || p.x > width || p.y < 0 || p.y > height) collisions++;
          for (const rect of obstacles) {
            if (p.x > rect.left && p.x < rect.right && p.y > rect.top && p.y < rect.bottom) collisions++;
          }
        }
        if (best && collisions * 10000 + length + penalty >= best.score) return;
      }
      const score = collisions * 10000 + length + penalty;
      if (!best || score < best.score) best = { curves, score };
    }

    for (const a of starts) {
      for (const b of ends) {
        const span = distance(a.point, b.point);
        for (const factor of [.35, .5, .7]) {
          const k = Math.max(18, span * factor);
          consider([[a.point, move(a.point, a.direction, k), move(b.point, b.direction, -k), b.point]],
            a.penalty + b.penalty);
        }
      }
    }

    const corridors = new Set<number>([HEADER + 14, HEADER + 26, height - 14, height - 26, height / 2]);
    const rows = [...new Set(groups.flatMap(group => group.names.map(name => group.absolute(name)!.y)))].sort((a, b) => a - b);
    rows.forEach((y, i) => {
      corridors.add(y);
      if (i > 0) corridors.add((rows[i - 1] + y) / 2);
    });

    const leftLanes = (group: Group) => [group.x + 14, group.x - gap / 2];
    const rightLanes = (group: Group) => [group.x + group.width - 14, group.x + group.width + gap / 2];

    for (const y of corridors) {
      const exits: { points: Point[]; penalty: number }[] = [];
      const entries: { points: Point[]; penalty: number }[] = [];

      for (const a of starts) {
        const p = a.point;
        if (!start.group) {
          const lanes = first ? leftLanes(first) : [];
          for (const x of lanes) {
            if (x > p.x + 2) exits.push({ points: [p, { x, y: p.y }, { x, y }], penalty: a.penalty });
          }
        } else if (a.side === "top" || a.side === "bottom") {
          if ((y - p.y) * a.direction.y > 4)
            exits.push({ points: [p, { x: p.x, y }], penalty: a.penalty });
        } else {
          const lanes = a.side === "right" ? rightLanes(start.group) : leftLanes(start.group);
          for (const x of lanes) {
            if ((x - p.x) * a.direction.x > 4)
              exits.push({ points: [p, { x, y: p.y }, { x, y }], penalty: a.penalty });
          }
        }
      }

      for (const b of ends) {
        const p = b.point;
        if (!end.group) {
          const lanes = last ? rightLanes(last) : [];
          for (const x of lanes) {
            if (x < p.x - 2) entries.push({ points: [{ x, y }, { x, y: p.y }, p], penalty: b.penalty });
          }
        } else if (b.side === "top" || b.side === "bottom") {
          if ((p.y - y) * b.direction.y > 4)
            entries.push({ points: [{ x: p.x, y }, p], penalty: b.penalty });
        } else {
          const lanes = b.side === "left" ? leftLanes(end.group) : rightLanes(end.group);
          for (const x of lanes) {
            if ((p.x - x) * b.direction.x > 4)
              entries.push({ points: [{ x, y }, { x, y: p.y }, p], penalty: b.penalty });
          }
        }
      }

      for (const a of exits) {
        for (const b of entries) {
          consider(rounded([...a.points, ...b.points]), a.penalty + b.penalty + 100);
        }
      }
    }

    const curves = best?.curves ?? [line(starts[0].point, ends[0].point)];
    return `M ${curves[0][0].x} ${curves[0][0].y} ` + curves.map(c =>
      `C ${c[1].x} ${c[1].y} ${c[2].x} ${c[2].y} ${c[3].x} ${c[3].y}`).join(" ");
  }

  const connections: { key: string; d: string; title: string; kind: string; from?: string; to?: string; active: boolean }[] = [];
  const isSelected = (group: Group, agent: string | undefined) =>
    !!agent && selection?.node === group.node.id && selection.agent === agent;

  if (first && firstPoint) {
    connections.push({
      key: "input", kind: "input", to: first.entry,
      d: route({ point: { x: terminalWidth, y: inputPoint.y } }, agentEnd(first, first.entry, firstPoint)),
      title: t("输入", "Input") + " → " + first.entry,
      active: isSelected(first, first.entry),
    });
  }
  for (let i = 0; i < groups.length; i++) {
    const group = groups[i];
    const next = groups[i + 1];
    const source = group.absolute(group.submitter);
    const target = next ? next.absolute(next.entry) : outputPoint;
    if (!source || !target) continue;
    const end: End = next
      ? agentEnd(next, next.entry, target)
      : { point: { x: outputPoint.x - terminalWidth / 2 - 4, y: outputPoint.y } };
    connections.push({
      key: next ? `transfer-${i}` : "output",
      kind: next ? "transfer" : "output",
      from: group.submitter,
      to: next?.entry,
      d: route(agentEnd(group, group.submitter, source), end),
      title: group.submitter + " → " + (next ? (next.node.title || next.node.id) + " · " + next.entry : t("输出", "Output")),
      active: isSelected(group, group.submitter) || (!!next && isSelected(next, next.entry)),
    });
  }

  const inputPath = connections.find(connection => connection.kind === "input")?.d;
  const outputPath = connections.find(connection => connection.kind === "output")?.d;

  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0;
    const started = performance.now();

    function shifted(d: string, kind: "input" | "output", dy: number) {
      const parts = d.split(" ");
      if (parts.length < 10) return d;
      const indices = kind === "input"
        ? [2, 5, 7]
        : [parts.length - 1, parts.length - 3, parts.length - 5];
      indices.forEach((index, i) => {
        parts[index] = String(Number(parts[index]) + dy * (i === 2 ? .5 : 1));
      });
      return parts.join(" ");
    }

    function render(dy: number) {
      for (const kind of ["input", "output"] as const) {
        const card = element!.querySelector<HTMLElement>(`.agent-topology-terminal[data-terminal="${kind}"]`);
        const path = element!.querySelector<SVGPathElement>(`.agent-topology-terminal-edge[data-terminal="${kind}"]`);
        if (card) card.style.transform = dy ? `translateY(${dy}px)` : "";
        const d = kind === "input" ? inputPath : outputPath;
        if (path && d) path.setAttribute("d", dy ? shifted(d, kind, dy) : d);
      }
    }

    function tick(now: number) {
      render(-3 * Math.sin((now - started) * 2 * Math.PI / 3600));
      frame = requestAnimationFrame(tick);
    }

    function configure() {
      cancelAnimationFrame(frame);
      render(0);
      if (!media.matches) frame = requestAnimationFrame(tick);
    }

    configure();
    media.addEventListener("change", configure);
    return () => {
      cancelAnimationFrame(frame);
      media.removeEventListener("change", configure);
      render(0);
    };
  }, [inputPath, outputPath]);

  return <div className="agent-topologies">
    <div className="agent-topologies-grid" ref={ref} data-count={nodes.length}>
      {groups.map(group => {
        const { node, names, positions, agentWidth, agentHeight, innerWidth, innerHeight } = group;
        const selected = selection?.node === node.id ? selection.agent : undefined;
        const edges = names.flatMap(from => [...new Set(contactNames(node.agents[from].contacts))]
          .filter(to => to !== from && positions.has(to))
          .map(to => ({ from, to })));
        return <section key={node.id} className="agent-topology" data-node={node.id}
          style={{ left: group.x, top: 0, width: group.width, height }}
          aria-label={(node.title || node.id) + " · " + t("角色连接拓扑", "Agent connection topology")}>
          <button type="button" className="agent-topology-head" title={(node.title || node.id) + " · " + node.id}
            aria-pressed={selection?.node === node.id && !selection.agent}
            onClick={() => onSelect({ node: node.id })}>
            <span className="agent-topology-head-prefix"><Boxes size={16} aria-hidden="true"/>{t("节点：", "Node:")}</span>
            <strong>{node.title || node.id}</strong>
            <small>{node.id}</small>
          </button>
          <div className="agent-topology-canvas">
            <svg width="100%" height="100%" viewBox={`0 0 ${innerWidth} ${innerHeight}`} role="group"
              aria-label={t("箭头表示允许发送消息的方向", "Arrows indicate allowed message directions")}>
              {edges.map(({ from, to }) => {
                const a = positions.get(from)!;
                const b = positions.get(to)!;
                const dx = b.x - a.x, dy = b.y - a.y;
                const length = Math.hypot(dx, dy) || 1;
                const reverse = contactNames(node.agents[to].contacts).includes(from);
                const offset = reverse ? Math.min(30, Math.max(16, length * .09)) : 0;
                const control = {
                  x: (a.x + b.x) / 2 - dy / length * offset,
                  y: (a.y + b.y) / 2 + dx / length * offset,
                };
                const start = boundary(a, control, agentWidth, agentHeight, 3);
                const end = boundary(b, control, agentWidth, agentHeight, 4);
                const active = selected === from || selected === to;
                return <path key={JSON.stringify([from, to])}
                  className="agent-topology-edge" data-from={from} data-to={to}
                  data-active={active ? "true" : "false"} data-muted={selected && !active ? "true" : "false"}
                  d={`M ${start.x} ${start.y} Q ${control.x} ${control.y} ${end.x} ${end.y}`}
                  markerEnd={`url(#${uid}-${active ? "active" : "normal"})`}>
                  <title>{from} → {to}</title>
                </path>;
              })}
              {names.map(name => {
                const point = positions.get(name)!;
                const role = node.agents[name];
                const active = selected === name;
                const submitter = node.delivery?.by === name;
                const model = plan.models[node.id + "." + name] || role.model || defaultModel;
                const labels = [
                  node.entry === name ? t("入口", "Entry") : "",
                  submitter ? t("交卷人", "Submitter") : "",
                ].filter(Boolean);
                const detail = labels.length ? labels.join(" · ") : model || "";
                const choose = () => onSelect({ node: node.id, agent: name });
                return <g key={name} className="agent-topology-node" role="button" tabIndex={0}
                  aria-pressed={active} aria-label={[name, ...labels].join(" · ")}
                  data-agent={name} data-submitter={submitter ? "true" : "false"}
                  transform={`translate(${point.x - agentWidth / 2}, ${point.y - agentHeight / 2})`}
                  onClick={choose}
                  onKeyDown={event => {
                    if (event.key === "Enter" || event.key === " ") {
                      event.preventDefault();
                      choose();
                    }
                  }}>
                  <title>{[name, ...labels, model].filter(Boolean).join(" · ")}</title>
                  <rect className="agent-topology-box" width={agentWidth} height={agentHeight} rx="10"/>
                  <Bot x={10} y={detail ? agentHeight / 2 - 18 : agentHeight / 2 - 8} width={16} height={16}
                    className="agent-topology-icon" aria-hidden="true"/>
                  <text className="agent-topology-name" x={32} y={detail ? agentHeight / 2 - 5 : agentHeight / 2 + 5}>
                    {truncate(name, agentWidth - 40, 14)}
                  </text>
                  {detail && <text className="agent-topology-detail" x={32} y={agentHeight / 2 + 14}>
                    {truncate(detail, agentWidth - 40, 12)}
                  </text>}
                </g>;
              })}
            </svg>
          </div>
        </section>;
      })}

      {[
        { kind: "input", point: inputPoint, label: t("输入", "Input"), detail: t("计划与参考资料", "Plan and references"), Icon: LogIn, show: !!firstPoint },
        { kind: "output", point: outputPoint, label: t("输出", "Output"), detail: t("交付结果", "Delivered result"), Icon: FolderOpen, show: !!lastPoint },
      ].filter(item => item.show).map(({ kind, point, label, detail, Icon }) =>
        <div key={kind} className="agent-topology-terminal" data-terminal={kind}
          style={{ left: point.x - terminalWidth / 2, top: point.y - terminalHeight / 2, width: terminalWidth, height: terminalHeight }}>
          <strong><Icon size={14} aria-hidden="true"/>{label}</strong>
          <small>{detail}</small>
        </div>)}

      <svg className="agent-topology-external" width={width} height={height} viewBox={`0 0 ${width} ${height}`}
        aria-label={t("节点输入与输出连接", "Node input and output connections")}>
        <defs>
          {["normal", "active"].map(kind => <marker key={kind} id={`${uid}-${kind}`} viewBox="0 0 10 10"
            refX="9" refY="5" markerWidth="8" markerHeight="8" markerUnits="userSpaceOnUse" orient="auto">
            <path d="M 0 0 L 10 5 L 0 10 z" className={`agent-topology-arrow ${kind}`}/>
          </marker>)}
        </defs>
        {connections.map(connection => <path key={connection.key}
          className="agent-topology-edge agent-topology-terminal-edge"
          data-terminal={connection.kind} data-from={connection.from} data-to={connection.to}
          data-active={connection.active ? "true" : "false"}
          data-muted={selection?.agent && !connection.active ? "true" : "false"}
          d={connection.d} markerEnd={`url(#${uid}-${connection.active ? "active" : "normal"})`}>
          <title>{connection.title}</title>
        </path>)}
      </svg>
    </div>
  </div>;
}
