import { useTranslation } from "react-i18next";

import { SMALL_BUTTON } from "../widgets/styles.ts";
import type { DiagramModel, DiagramNode } from "./toMermaid.ts";

interface DiagramTableProps {
  model: DiagramModel;
  /** Go to the form entry of a node. */
  onShow: (node: DiagramNode) => void;
}

/**
 * The record diagram as a table (Step 2.13): the accessible equivalent of the drawing (spec
 * §6.9), one row per node with its class, label, literals and the links that reach it, and a
 * button to go to it in the form. It lists every node, also those a large drawing leaves out.
 */
export function DiagramTable({ model, onShow }: DiagramTableProps) {
  const { t } = useTranslation("graph");
  const incoming = new Map<string, string[]>();
  for (const edge of model.edges) {
    const list = incoming.get(edge.to) ?? [];
    list.push(t("diagram.link", { node: edge.from, property: edge.property }));
    incoming.set(edge.to, list);
  }
  return (
    <div className="w-full overflow-x-auto">
      <table className="w-full border-collapse text-start text-sm" data-testid="diagram-table">
        <caption className="sr-only">
          {t("diagram.table_caption", { count: model.nodes.length })}
        </caption>
        <thead>
          <tr className="border-b border-slate-300 text-slate-900">
            <th scope="col" className="px-2 py-1 text-start">
              {t("diagram.column_node")}
            </th>
            <th scope="col" className="px-2 py-1 text-start">
              {t("diagram.column_class")}
            </th>
            <th scope="col" className="px-2 py-1 text-start">
              {t("diagram.column_label")}
            </th>
            <th scope="col" className="px-2 py-1 text-start">
              {t("diagram.column_from")}
            </th>
            <th scope="col" className="px-2 py-1 text-start">
              {t("diagram.column_actions")}
            </th>
          </tr>
        </thead>
        <tbody>
          {model.nodes.map((node) => (
            <tr
              key={node.alias}
              className="border-b border-slate-200 align-top text-slate-900"
              data-diagram-row={node.alias}
            >
              <th scope="row" className="px-2 py-1 text-start font-mono font-normal">
                {node.alias}
              </th>
              <td className="px-2 py-1">{node.type ?? ""}</td>
              <td className="px-2 py-1">
                <ul>
                  {node.label !== null && <li>{node.label}</li>}
                  {node.reference !== null && <li className="break-all">{node.reference}</li>}
                  {node.literals.map(({ key, value }, index) => (
                    <li key={`${key}-${String(index)}`}>{t("diagram.literal", { key, value })}</li>
                  ))}
                  {node.moreLiterals > 0 && (
                    <li>{t("diagram.more_literals", { count: node.moreLiterals })}</li>
                  )}
                </ul>
              </td>
              <td className="px-2 py-1">
                <ul>
                  {(incoming.get(node.alias) ?? []).map((link, index) => (
                    <li key={`${link}-${String(index)}`}>{link}</li>
                  ))}
                </ul>
              </td>
              <td className="px-2 py-1">
                <button
                  type="button"
                  className={SMALL_BUTTON}
                  onClick={() => onShow(node)}
                  aria-label={t("diagram.show_named", { node: node.alias })}
                >
                  {t("diagram.show")}
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
