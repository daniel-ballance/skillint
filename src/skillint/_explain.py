from dataclasses import dataclass
from pathlib import PurePosixPath

from skillint._codex import MANIFEST
from skillint._model import SKILL_MD, Skill, is_legal_root
from skillint._reach import SkillAnalysis
from skillint._targets import Target, ships


@dataclass(frozen=True, slots=True)
class Explanation:
    skill: str
    path: str
    reason: str
    chain: tuple[str, ...]
    targets: tuple[str, ...]


def explain(
    skill: Skill, analysis: SkillAnalysis, targets: tuple[Target, ...]
) -> tuple[Explanation, ...]:
    graph = analysis.graph
    parents: dict[PurePosixPath, PurePosixPath] = {}
    for edge in graph.edges:
        if edge.source in graph.hops and graph.hops[edge.source] + 1 == graph.hops.get(edge.target):
            parents.setdefault(edge.target, edge.source)

    def decision(path: PurePosixPath) -> Explanation:
        chain: tuple[str, ...] = ()
        if path in graph.hops:
            route = [path]
            while route[-1] != SKILL_MD:
                route.append(parents[route[-1]])
            chain = tuple(str(item) for item in reversed(route))
            reason = "reachable"
        elif path in analysis.codex.paths:
            reason = "codex"
            chain = (str(MANIFEST),) if path == MANIFEST else (str(MANIFEST), str(path))
        elif is_legal_root(path):
            reason = "legal"
        elif path in graph.dev_only:
            reason = "dev-only"
        elif SKILL_MD not in graph.hops:
            reason = "no-entry-point"
        else:
            reason = "unreachable"
        included = tuple(
            target.value
            for target in targets
            if reason not in ("unreachable", "no-entry-point") and ships(path, analysis, target)
        )
        return Explanation(skill.display_root, str(path), reason, chain, included)

    return tuple(decision(file.path) for file in skill.files)
