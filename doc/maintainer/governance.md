# Governance
This document defines how much authority agentic LLM agents (i.e. AI) hold in each domain of this project. It applies to all agents of everyone who works on the project regardless of what tool or vendor drives the agent.

A decision that spans domains takes the least authority among them, and a row for one component or repository overrides the general row. Where it is unclear which domain a decision falls in, it takes the least authority among the candidates, and the agent raises the ambiguity when it reports its work done, so this document can be clarified.

Governance, meaning this document and the instructions the repository gives agents, holds at most **Supervised** authority. No row, default, or other document raises it, because an agent that could change these files on its own could grant itself any authority.

## Definitions

| Level | What an agent may do |
| --- | --- |
| **None** | Humans make every judgment and do every task in the domain. An agent asked for such a task does not do it. It gives the human the exact command to run, or a non-destructive diff, draft, or steps to follow. |
| **Supervised** | Humans make every judgment. An agent may carry out a well-scoped plan or offer suggestions, but it halts at the first unknown it meets and hands that to a human. An unknown is any choice the approved intent leaves open, even between equally good options, and halting stops only the work that depends on it. A human approves every change before it *exists*, though approving its intent is enough. An agent told to "make the function return false if any of its parameters is null" or to "refactor the boilerplate the functions in this file share" may carry it out without showing a human the result first. |
| **Delegated** | Humans own the judgment, but an agent may settle open decisions itself during execution. |
| **Autonomous** | An agent may make judgments without consulting anyone, and has full discretion over how the domain's tasks are done. |

The default authority level, for a domain with no row or a blank cell, is **Supervised**.

A change ships when a release that includes it is published.

## Domains

| Domain | Agent Authority | Description |
| --- | --- | --- |
| Project | None | What the project is for, its scope, its license, and the principles that bind its design |
| Governance | Supervised | This document, and the instructions the repository gives agents, such as an `AGENTS.md` |
| Architecture | Supervised | Structure between components, the interfaces between them, runtime dependencies, supported platforms and language versions, and persistent data formats. The layout inside one component is Implementation |
| Design | Delegated | Behavior a user, client, or operator observes: a public interface, a format, a message, a log line or telemetry an operator reads, and the requirements that specify it |
| Compatibility | Supervised | Whether a change may break behavior a released version promised, and how users are moved off the old behavior |
| Documentation: user | Supervised | How the documentation for the project's users explains the project, and how it is laid out. An edit that only records a decision made in another domain takes that domain's authority |
| Documentation: maintainer | Delegated | What the documentation for people who work on the project says, and how it is laid out |
| Management | Delegated | Priorities, the order of work, and the scope of each piece of work |
| Toolchain | Supervised | Build system, development tools, and CI/CD |
| Releases | None | Versions, when to release, and release notes |
| Access | None | Credentials, secrets, repository and package-registry settings, and who may publish or merge |
| Testing: the bar | Delegated | The checks a change must pass to land, and what may skip or loosen them |
| Testing | Autonomous | What must be tested, and the test infrastructure |
| Review | Supervised | Checking a finished change before it ships, and approving or rejecting it, whatever authority the change's own domain holds |
| Implementation | Autonomous | Code structure, names inside a component, tuning constants, and other code choices no other row covers |

## Best Practices
- Where a task crosses domains of different authority levels, split it so each agent works at one level: hand each part to its own agent, such as a subagent, rather than have one agent switch rules partway through. An agent holding one level's rules for its whole run is less likely to carry one level's freedoms into another's domain.
