// Demo only: highlights overspent envelopes.
document.querySelectorAll(".demo-envelope").forEach((node) => {
  if (Number(node.dataset.left) < 0) {
    node.classList.add("demo-envelope--over");
  }
});
