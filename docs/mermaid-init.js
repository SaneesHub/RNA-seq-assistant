document.addEventListener("DOMContentLoaded", () => {
  for (const code of document.querySelectorAll("pre > code.language-mermaid")) {
    const diagram = document.createElement("div");
    diagram.className = "mermaid";
    diagram.textContent = code.textContent;
    code.parentElement.replaceWith(diagram);
  }
  mermaid.initialize({startOnLoad: false, securityLevel: "strict"});
  mermaid.run({querySelector: ".mermaid"});
});
