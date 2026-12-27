import { afterEach, expect, it } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import DonutChart from "./DonutChart";

afterEach(cleanup);

const data = [
  { label: "Gold", value: 1, color: "#b58a1c" },
  { label: "Green", value: 3, color: "#2f8f57" },
  { label: "Red", value: 0, color: "#c65353" },
];
const chart = (items = data) => <DonutChart data={items} centerLabel="criteria" ariaLabel="Criterion ratings" valueLabel="criteria" showAllItems />;

it("shows the hovered segment count and share, then restores the total", () => {
  render(chart());
  const plot = screen.getByRole("group", { name: "Criterion ratings" });
  const green = within(plot).getByRole("button", { name: "Green: 3 criteria (75%)" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.mouseEnter(green);
  expect(screen.getByRole("tooltip")).toHaveTextContent("Green3 criteria · 75%");
  expect(green).toHaveAttribute("aria-describedby", screen.getByRole("tooltip").id);
  fireEvent.mouseLeave(green);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(screen.getByText("4")).toBeInTheDocument();
});

it("supports keyboard focus, activation and Escape on a segment", () => {
  render(chart());
  const gold = within(screen.getByRole("group", { name: "Criterion ratings" })).getByRole("button", { name: "Gold: 1 criteria (25%)" });
  fireEvent.focus(gold);
  expect(screen.getByRole("tooltip")).toHaveTextContent("1 criteria · 25%");
  fireEvent.keyDown(gold, { key: "Escape" });
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  fireEvent.keyDown(gold, { key: "Enter" });
  expect(screen.getByRole("tooltip")).toHaveTextContent("Gold");
  fireEvent.blur(gold);
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
});

it("lets legend selection show zero categories and touch selection show a segment", () => {
  render(chart());
  const red = screen.getByRole("button", { name: "Red: 0 criteria (0%)" });
  fireEvent.click(red);
  expect(screen.getByRole("tooltip")).toHaveTextContent("Red0 criteria · 0%");
  const green = within(screen.getByRole("group", { name: "Criterion ratings" })).getByRole("button", { name: "Green: 3 criteria (75%)" });
  fireEvent.click(green);
  expect(screen.getByRole("tooltip")).toHaveTextContent("Green3 criteria · 75%");
});

it("shows an empty state and clears details when a selected category leaves scope", () => {
  const { rerender } = render(chart());
  fireEvent.mouseEnter(screen.getAllByRole("button", { name: "Green: 3 criteria (75%)" })[0]);
  rerender(chart([]));
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(screen.getByText("No records in scope")).toBeInTheDocument();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  rerender(chart(data.map(item => ({ ...item, value: 0 }))));
  expect(screen.getByText("No records in scope")).toBeInTheDocument();
  expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
  expect(screen.queryByText(/NaN|Infinity/)).not.toBeInTheDocument();
});

it("updates hovered details from the current filtered data", () => {
  const { rerender } = render(chart());
  fireEvent.mouseEnter(screen.getAllByRole("button", { name: "Green: 3 criteria (75%)" })[0]);
  rerender(chart([{ ...data[1], value: 5 }]));
  expect(screen.getByRole("tooltip")).toHaveTextContent("5 criteria · 100%");
});
