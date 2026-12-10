import type { MockType } from "./api";

export const MOCK_TYPES: { type: MockType; name: string; about: string }[] = [
  {
    type: "concept",
    name: "Concepts",
    about: "ML and NLP questions with two-minute spoken answers, and follow-ups on depth.",
  },
  {
    type: "coding",
    name: "Coding",
    about: "One or two algorithm problems: clarify, explain, write the code, give the complexity.",
  },
  {
    type: "design",
    name: "ML system design",
    about: "One open problem, from requirements and data to evaluation, serving and trade-offs.",
  },
  {
    type: "research",
    name: "Research deep dive",
    about: "Your own projects and papers, as in a research scientist or PhD interview.",
  },
];

export function mockName(type: MockType | undefined): string {
  return MOCK_TYPES.find((mock) => mock.type === type)?.name ?? "Mock interview";
}
