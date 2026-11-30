import { useTranslation } from "react-i18next";

import { importProblems, writeProblems } from "./editing.ts";

/**
 * The problems of a refused write (`LAE-VOCAB-003`: a JSON path into what was sent and the rule
 * it broke) or import (`LAE-VOCAB-006`: the loader's lines, naming file and path), as a list.
 */
export function ProblemList({ params }: { params: Record<string, unknown> }) {
  const { t } = useTranslation("vocab_admin");
  const written = writeProblems(params);
  const imported = importProblems(params);
  if (written.length === 0 && imported.length === 0) {
    return null;
  }
  return (
    <ul className="ms-5 list-disc">
      {written.map((problem, index) => (
        <li key={`w${String(index)}`}>
          {t("problems.item", {
            path: problem.path,
            rule: t(`problems.keywords.${problem.keyword}`, {
              defaultValue: problem.keyword,
            }),
          })}
        </li>
      ))}
      {imported.map((line, index) => (
        <li key={`i${String(index)}`}>
          <code>{line}</code>
        </li>
      ))}
    </ul>
  );
}
