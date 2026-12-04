/** Route of the Batch Staging Wizard (Step 2.15; `publish`). `?batch=<id>` opens an import. */
export const IMPORT_PATH = "/import";

/** The wizard's address for the import `batchId` (what `lae import … --stage` prints). */
export function importPath(batchId: string): string {
  return `${IMPORT_PATH}?batch=${encodeURIComponent(batchId)}`;
}
