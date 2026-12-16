// On phones, tables are shown as stacked cards. Each cell gets its column
// heading in `data-label` so the card can show "Heading: value".
function labelTables(root: ParentNode): void {
  root.querySelectorAll<HTMLTableElement>(".table-wrap table").forEach((table) => {
    const headings = Array.from(table.querySelectorAll("thead th")).map((th) => th.textContent?.trim() ?? "");
    table.querySelectorAll("tbody tr").forEach((row) => {
      Array.from(row.children).forEach((cell, index) => {
        const heading = headings[index];
        if (heading && cell.getAttribute("data-label") !== heading) cell.setAttribute("data-label", heading);
      });
    });
  });
}

export function installTableLabels(): void {
  let scheduled = false;
  const run = () => {
    scheduled = false;
    labelTables(document);
  };
  new MutationObserver(() => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(run);
    }
  }).observe(document.body, { childList: true, subtree: true });
  run();
}
