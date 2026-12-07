"""Collection: loading every fac.py under the root, then validating their rules and tasks as one project and building their graph, before any recipe executes."""

from __future__ import annotations

import ast
import bisect
import contextlib
import gc
import os
import posixpath
from collections.abc import Callable, Generator
from typing import NamedTuple

from facere._context import (
    Context,
    FacPy,
    GroupDeclaration,
    Location,
    Pool,
    calc_path_key,
    is_outside_root,
    is_within,
    iter_self_and_parents,
    normalize,
)
from facere._define import Definition, define_all, diagnose
from facere._diagnostics import Diagnostic, FacereError, Note
from facere._engine import Graph, Step
from facere._fingerprint import Fingerprint, hash_fingerprints, hash_store_codes
from facere._frozen import Frozen
from facere._hash import UnhashableValueError, calc_value_digest
from facere._load import Loaded, Loader, validate_imports
from facere._names import Group, Names, ScopeEntry, build_group, calc_target, join_name
from facere._targets import validate_groups
from facere._virtuals import DeclaredStore, SourceEntry, Stores, VirtualEntry, find_shown


class Project(Frozen):
    """A root's rules and tasks, from the `fac_pys` it loaded, in load order. `by_name` maps each dotted name to its definitions, none for the name of a rule whose each= is empty, and holds no definition whose directory gives no name. `groups` holds each group, in declaration order. `scopes` maps the target of each scope, of a directory holding a fac.py or of a fac.Scope value a definition or group lies in, as calc_target returns it, to its entry, and `names` resolves the names of definitions, groups, and scopes to what they build. `graph` holds one step per definition, in order, whose keys are paths as normalize returns them and the engine keys of virtual outputs, whose digest is that of the rule's fingerprint, by rule in `fingerprints`, `pool_sizes` how many steps of each pool the graph names may run at once, and `producers_by_key` maps the path key of each output to its rule.

    `stores` holds each store a rule declares a virtual output of, by id, `virtuals` each virtual output by engine key, `sources` each virtual source by engine key, and `file_stores` the id of each FileStore by the path key of its file. `_virtual_targets` maps how messages show each virtual output a rule writes to its engine key.
    """

    __slots__ = (
        "_virtual_targets",
        "by_name",
        "definitions",
        "fac_pys",
        "file_stores",
        "fingerprints",
        "graph",
        "groups",
        "names",
        "pool_sizes",
        "producers_by_key",
        "scopes",
        "shared_modules",
        "sources",
        "stores",
        "virtuals",
    )
    fac_pys: tuple[FacPy, ...]
    definitions: tuple[Definition, ...]
    by_name: dict[str, list[Definition]]
    groups: tuple[Group, ...]
    scopes: dict[str, ScopeEntry]
    names: Names
    graph: Graph
    fingerprints: dict[Definition, Fingerprint]
    pool_sizes: dict[str, int]
    producers_by_key: dict[str, Definition]
    shared_modules: frozenset[str]
    stores: dict[str, DeclaredStore]
    virtuals: dict[str, VirtualEntry]
    sources: dict[str, SourceEntry]
    file_stores: dict[str, str]
    _virtual_targets: dict[str, str]

    def __init__(
        self,
        fac_pys: tuple[FacPy, ...],
        definitions: tuple[Definition, ...],
        by_name: dict[str, list[Definition]],
        groups: tuple[Group, ...],
        scopes: dict[str, ScopeEntry],
        names: Names,
        graph: Graph,
        fingerprints: dict[Definition, Fingerprint],
        pool_sizes: dict[str, int],
        producers_by_key: dict[str, Definition],
        shared_modules: frozenset[str],
        stores: dict[str, DeclaredStore],
        virtuals: dict[str, VirtualEntry],
        sources: dict[str, SourceEntry],
        file_stores: dict[str, str],
        virtual_targets: dict[str, str],
    ) -> None:
        object.__setattr__(self, "fac_pys", fac_pys)
        object.__setattr__(self, "definitions", definitions)
        object.__setattr__(self, "by_name", by_name)
        object.__setattr__(self, "groups", groups)
        object.__setattr__(self, "scopes", scopes)
        object.__setattr__(self, "names", names)
        object.__setattr__(self, "graph", graph)
        object.__setattr__(self, "fingerprints", fingerprints)
        object.__setattr__(self, "pool_sizes", pool_sizes)
        object.__setattr__(self, "producers_by_key", producers_by_key)
        object.__setattr__(self, "shared_modules", shared_modules)
        object.__setattr__(self, "stores", stores)
        object.__setattr__(self, "virtuals", virtuals)
        object.__setattr__(self, "sources", sources)
        object.__setattr__(self, "file_stores", file_stores)
        object.__setattr__(self, "_virtual_targets", virtual_targets)

    def show(self, key: str) -> str:
        """Return how messages show the engine key `key`: a path as it is, a virtual output as its store or rule and key, and a virtual source as its key."""
        entry = self.virtuals.get(key) or self.sources.get(key)
        return key if entry is None else entry.text

    def find_virtual_writer(self, text: str, root: str) -> Definition | None:
        """Return the rule writing the virtual output that `text` names as a target does, such as `build/rows.txt[7]` or `page[about]`, or None."""
        shown = find_shown(text, root)
        key = None if shown is None else self._virtual_targets.get(shown)
        if key is None:
            return None
        return self.definitions[self.graph.producers[key]]

    def find_store_writers(self, path: str) -> list[Definition]:
        """Return the rules writing to the FileStore whose file is `path`, as normalize returns it, in definition order."""
        store = self.file_stores.get(calc_path_key(path))
        if store is None:
            return []
        return self._find_rules({store}, set())

    def find_holder(self, path: str) -> Definition | None:
        """Return the rule outputting a directory that holds `path`, as normalize returns it, or None."""
        for parent in iter_self_and_parents(posixpath.dirname(calc_path_key(path))):
            holder = self.producers_by_key.get(parent)
            if holder is not None:
                return holder
        return None

    def find_rules_within(self, directory: str) -> list[Definition]:
        """Return the rules with an output that is `directory`, as normalize returns it, or lies inside it, or writing to a FileStore whose file does, in definition order."""
        key = calc_path_key(directory)

        def is_inside(path_key: str) -> bool:
            return is_within(path_key, key) and not is_outside_root(path_key)

        rules = {rule for output, rule in self.producers_by_key.items() if is_inside(output)}
        stores = {store for path_key, store in self.file_stores.items() if is_inside(path_key)}
        return self._find_rules(stores, rules)

    def _find_rules(self, stores: set[str], rules: set[Definition]) -> list[Definition]:
        """Return the `rules` and those writing to any of `stores`, in definition order."""
        return [
            definition
            for definition in self.definitions
            if definition in rules
            or any(self.virtuals[key].store in stores for key in definition.virtual_outputs)
        ]


def collect(context: Context, loader: Loader) -> Project:
    """Load every fac.py through `loader` and return their validated rules and tasks, raising one FacereError listing every problem found.

    Where `context.is_process_start`, what the process holds once collection ends stays frozen out of the cyclic garbage collector's passes until `thaw`, as the project lives until the invocation ends.
    """
    try:
        loaded = loader.load()
        # Only after loading, so the fac.py files' own code runs with the collector as they left it.
        with _freezing(context):
            return _collect(context, loaded)
    except FacereError:
        if context.observed is not None:
            context.observed.note_collection_failed()
        raise


@contextlib.contextmanager
def _freezing(context: Context) -> Generator[None]:
    """Pause the cyclic garbage collector over the block, then freeze every object it tracks, out of its later passes until `thaw`, where `context.is_process_start`: passes over a large project's objects, which live until the invocation ends, cost a no-op much and find next to no garbage. Freezing reaches every object, so only where the command line started the process, which no other code shares."""
    if not context.is_process_start or not gc.isenabled():
        yield
        return
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        gc.enable()


def thaw(context: Context) -> None:
    """Return what `collect` froze to the cyclic garbage collector, once the invocation that `context` belongs to is done with its projects."""
    if context.is_process_start:
        gc.unfreeze()


def _collect(context: Context, loaded: Loaded) -> Project:
    errors: list[Diagnostic] = []
    trees: dict[str, ast.Module] = {}
    with context.timing("parse"):
        validate_imports(context, loaded, trees, errors)
    stores = Stores(context.root)
    empty_names: set[str] = set()
    with context.timing("define"):
        definitions = tuple(define_all(context, loaded.module_globals, stores, errors, empty_names))
    _validate_outputs(context, definitions, errors)
    producers = {output: definition for definition in definitions for output in definition.outputs}
    by_name: dict[str, list[Definition]] = {name: [] for name in empty_names}
    by_target: dict[str, list[Definition]] = {}
    for definition in definitions:
        by_target.setdefault(definition.target, []).append(definition)
        if definition.name is not None:
            by_name.setdefault(definition.name, []).append(definition)
    group_declarations = tuple(context.groups)
    groups = tuple(build_group(declaration) for declaration in group_declarations)
    scope_uses = _list_scope_uses(definitions, group_declarations, groups)
    scopes = _map_scopes(loaded.fac_pys, scope_uses, errors)
    _validate_names(by_target, scopes, errors)
    _validate_group_names(groups, by_target, scopes, errors)
    outputs_by_key = {calc_path_key(output): output for output in producers}
    producers_by_key = {key: producers[output] for key, output in outputs_by_key.items()}
    users = _find_store_users(definitions, stores)
    file_stores = stores.calc_file_stores()
    writers = _validate_virtuals(definitions, stores, users, file_stores, errors)
    related = _map_related_outputs(definitions, outputs_by_key)
    file_store_outputs = _map_file_store_outputs(stores, writers)
    with context.timing("fingerprint"):
        store_codes = hash_store_codes(context, stores, users, trees, errors)
        fingerprints = hash_fingerprints(
            context, definitions, producers_by_key.keys(), stores, store_codes, trees, errors
        )
    _validate_inputs(
        context, definitions, producers, outputs_by_key, related, file_store_outputs, errors
    )
    declared_stores = _declare_stores(stores, users, errors)
    if errors:
        raise FacereError(*errors)
    pools = {
        definition.pool: f"pool {number}"
        for number, definition in enumerate(definitions)
        if definition.pool is not None
    }
    graph = _build_graph(definitions, related, file_store_outputs, fingerprints, pools)
    if graph.cycle is not None:
        raise FacereError(_build_cycle_error(definitions, graph.cycle, related, file_store_outputs))
    shared_modules = frozenset(
        calc_path_key(normalize(path, context.root)) for path in loaded.sources
    )
    pool_sizes = {name: pool.size for pool, name in pools.items()}
    virtuals = {
        key: VirtualEntry(store, virtual.key, stores.show(key, writers[key].target))
        for key, (store, virtual) in stores.entries.items()
        if key in writers
    }
    sources = {}
    for key, virtual in stores.sources.items():
        assert virtual.fingerprint is not None
        sources[key] = SourceEntry(virtual.key, virtual.fingerprint, stores.show(key, None))
    project = Project(
        loaded.fac_pys,
        definitions,
        by_name,
        groups,
        scopes,
        Names(loaded.fac_pys, definitions, empty_names, groups, scopes),
        graph,
        fingerprints,
        pool_sizes,
        producers_by_key,
        shared_modules,
        declared_stores,
        virtuals,
        sources,
        file_stores,
        {entry.text: key for key, entry in virtuals.items()},
    )
    group_errors = validate_groups(project, context.root)
    if group_errors:
        raise FacereError(*group_errors)
    return project


def _map_file_store_outputs(
    stores: Stores, writers: dict[str, Definition]
) -> dict[str, tuple[str, ...]]:
    """Return the engine key of each virtual output a rule writes to each FileStore, by the path key of its file, which a rule reading the whole file is ordered after."""
    path_keys = {store_id: calc_path_key(path) for store_id, path in stores.paths.items()}
    outputs: dict[str, list[str]] = {}
    for key, (store_id, _) in stores.entries.items():
        path_key = path_keys.get(store_id)
        if path_key is not None and key in writers:
            outputs.setdefault(path_key, []).append(key)
    return {path_key: tuple(keys) for path_key, keys in outputs.items()}


def _find_store_users(definitions: tuple[Definition, ...], stores: Stores) -> dict[str, Definition]:
    """Return the first definition declaring a virtual output of each store, by store id."""
    users: dict[str, Definition] = {}
    for definition in definitions:
        for key in (*definition.virtual_outputs, *definition.virtual_inputs):
            users.setdefault(stores.entries[key][0], definition)
    return users


def _validate_virtuals(
    definitions: tuple[Definition, ...],
    stores: Stores,
    users: dict[str, Definition],
    file_stores: dict[str, str],
    errors: list[Diagnostic],
) -> dict[str, Definition]:
    """Fail a virtual output two rules write, one a rule reads that no rule writes, a FileStore's path a rule outputs as a file, and two FileStore values on one path, compared without case, and return the rule writing each virtual output, by engine key."""
    claims: dict[str, list[Definition]] = {}
    for definition in definitions:
        for key in definition.virtual_outputs:
            claims.setdefault(key, []).append(definition)
    for key, claimants in claims.items():
        if len(claimants) < 2:
            continue
        notes = tuple(
            Note(
                definition.location,
                f"{definition.label} outputs {stores.show(key, definition.target)}",
            )
            for definition in claimants
        )
        message = f"{len(claimants)} rules output {stores.show(key, claimants[0].target)}"
        errors.append(diagnose(claimants[0], message, notes))
    for definition in definitions:
        for key in definition.virtual_inputs:
            if key not in claims:
                message = f"{definition.label} inputs {stores.show(key, None)}, which no rule outputs, though a store is never a source, and an input no rule writes is a fac.Virtual given fingerprint="
                errors.append(diagnose(definition, message))
    for definition in definitions:
        for output in definition.outputs:
            user = users.get(file_stores.get(calc_path_key(output), ""))
            if user is None:
                continue
            message = f"{definition.label} outputs {output}, which holds the virtual outputs of a FileStore"
            note = Note(user.location, f"{user.label} declares a virtual output of it")
            errors.append(diagnose(definition, message, (note,)))
    ids_by_path: dict[str, list[str]] = {}
    for store_id, path in stores.paths.items():
        ids_by_path.setdefault(calc_path_key(path), []).append(store_id)
    for store_ids in ids_by_path.values():
        objects = [store for store_id in store_ids for store in stores.objects[store_id]]
        if len(objects) < 2:
            continue
        first_users = {
            id(virtual.store): definition
            for definition in reversed(definitions)
            for virtual in (
                *definition.virtual_outputs.values(),
                *definition.virtual_inputs.values(),
            )
        }
        sharing = [first_users[id(store)] for store in objects if id(store) in first_users]
        notes = tuple(
            Note(definition.location, f"{definition.label} declares a virtual output of one")
            for definition in sharing
        )
        message = f"{len(objects)} FileStore values share the path {stores.paths[store_ids[0]]}"
        if len(store_ids) > 1:
            message += ", compared without case"
        errors.append(diagnose(sharing[0], message, notes))
    return {key: claimants[0] for key, claimants in claims.items()}


def _declare_stores(
    stores: Stores, users: dict[str, Definition], errors: list[Diagnostic]
) -> dict[str, DeclaredStore]:
    """Return each store a definition declares a virtual output of, by store id, with what its attributes hold as collection ends."""
    declared = {}
    for store_id, objects in stores.objects.items():
        user = users.get(store_id)
        if user is None:
            continue
        value = objects[0]
        path = stores.paths.get(store_id)
        name = path or type(value).__qualname__
        try:
            attributes = calc_value_digest(value)
        except UnhashableValueError as error:
            message = f"store {name} holds an attribute of type {error.type_name}, which Facere can't hash, since {error.reason}"
            errors.append(diagnose(user, message))
            continue
        declared[store_id] = DeclaredStore(store_id, value, path, name, attributes, user.location)
    return declared


def _map_related_outputs(
    definitions: tuple[Definition, ...], outputs_by_key: dict[str, str]
) -> dict[str, tuple[str, ...]]:
    """Map each path a definition must have built first to the outputs that reading it reads: the path itself, a directory holding it, and each path inside it, as a directory input reads every file it holds."""
    keys = sorted(outputs_by_key)
    related: dict[str, tuple[str, ...]] = {}
    for definition in definitions:
        for path in definition.prerequisites:
            if path in related:
                continue
            key = calc_path_key(path)
            exact = [path] if outputs_by_key.get(key) == path else []
            holding = [
                outputs_by_key[parent]
                for parent in iter_self_and_parents(posixpath.dirname(key))
                if parent in outputs_by_key
            ]
            inside = [outputs_by_key[inner] for inner in _find_keys_inside(key, keys)]
            related[path] = tuple(dict.fromkeys([*exact, *holding, *inside]))
    return related


def _build_graph(
    definitions: tuple[Definition, ...],
    related: dict[str, tuple[str, ...]],
    file_store_outputs: dict[str, tuple[str, ...]],
    fingerprints: dict[Definition, Fingerprint],
    pools: dict[Pool, str],
) -> Graph:
    """Return a step per definition, ordered after the rule of each output related to a path the definition must have built first, and of each virtual output of a FileStore whose file it inputs. Only an input's own content makes its step stale, so every other related output is order-only."""
    steps = []
    for definition in definitions:
        outputs = [output for path in definition.prerequisites for output in related[path]]
        if file_store_outputs and definition.inputs:
            outputs.extend(
                key
                for path in definition.inputs
                for key in file_store_outputs.get(calc_path_key(path), ())
            )
        order_only = definition.order_only
        if outputs:
            inputs = frozenset(definition.inputs)
            order_only = tuple(
                dict.fromkeys(path for path in (*order_only, *outputs) if path not in inputs)
            )
        fingerprint = fingerprints.get(definition)
        steps.append(
            Step(
                "" if fingerprint is None else fingerprint.calc_digest(),
                (*definition.inputs, *definition.virtual_inputs, *definition.virtual_sources),
                order_only,
                definition.keys,
                definition.is_always,
                None if definition.pool is None else pools[definition.pool],
            )
        )
    return Graph(steps)


def _find_keys_inside(directory: str, keys: list[str]) -> list[str]:
    """Return the sorted `keys` that lie inside `directory`, a path key as normalize returns it."""
    if directory == ".":
        return [key for key in keys if not is_outside_root(key)]
    # "0" follows "/", so the range holds exactly the keys starting with the directory and a "/".
    start = bisect.bisect_left(keys, f"{directory}/")
    return keys[start : bisect.bisect_left(keys, f"{directory}0", start)]


def _validate_outputs(
    context: Context, definitions: tuple[Definition, ...], errors: list[Diagnostic]
) -> None:
    claims: dict[str, list[tuple[Definition, str]]] = {}
    state_key = calc_path_key(context.state_dir)
    for definition in definitions:
        for output in definition.outputs:
            key = calc_path_key(output)
            claims.setdefault(key, []).append((definition, output))
            if is_within(key, state_key) or is_within(state_key, key):
                message = f"{definition.label} outputs {output}, which holds Facere's state"
                errors.append(diagnose(definition, message))
    for claimants in claims.values():
        if len(claimants) > 1:
            notes = tuple(
                Note(definition.location, f"{definition.label} outputs {output}")
                for definition, output in claimants
            )
            message = f"{len(claimants)} outputs claim {claimants[0][1]}, compared without case"
            errors.append(diagnose(claimants[0][0], message, notes))
    _validate_held_outputs(claims, errors)


def _validate_held_outputs(
    claims: dict[str, list[tuple[Definition, str]]], errors: list[Diagnostic]
) -> None:
    """Fail each output lying in a directory another rule outputs, since a directory output owns everything in it. `claims` maps each output's path key to the rules outputting it and the path each gives."""
    seen: set[str] = set()
    holding: list[str] = []
    # Each directory is visited once, so this costs about one step per output on the no-op path.
    for key in claims:
        parent = key.rpartition("/")[0]
        while parent and parent not in seen:
            seen.add(parent)
            if parent in claims:
                holding.append(parent)
            parent = parent.rpartition("/")[0]
    if not holding:
        return
    keys = sorted(claims)
    for directory in sorted(holding):
        for key in _find_keys_inside(directory, keys):
            errors.extend(_build_held_errors(claims[key], claims[directory]))


def _build_held_errors(
    claimants: list[tuple[Definition, str]], holders: list[tuple[Definition, str]]
) -> list[Diagnostic]:
    errors = []
    for definition, output in claimants:
        for holder, directory in holders:
            if holder is definition:
                continue
            message = f"{definition.label} outputs {output}, which lies in {directory}, which {holder.label} outputs, and a directory output owns everything in it"
            note = Note(holder.location, f"{holder.label} outputs {directory}")
            errors.append(diagnose(definition, message, (note,)))
    return errors


class _ScopeUse(NamedTuple):
    """A definition or group, as messages show it, in `member`, declared at `location` and `origin` by the fac.py at `fac_py`, relative to the root, lying in the fac.Scope whose name parts and defaults are `parts` and `defaults`."""

    fac_py: str
    parts: tuple[str, ...]
    defaults: tuple[bool, ...]
    member: str
    location: Location
    origin: Location


def _list_scope_uses(
    definitions: tuple[Definition, ...],
    group_declarations: tuple[GroupDeclaration, ...],
    groups: tuple[Group, ...],
) -> list[_ScopeUse]:
    """Return each fac.Scope value a definition holds, or a group was declared in, through scope.group, in order."""
    uses = [
        _ScopeUse(
            definition.fac_py,
            definition.scope.parts,
            definition.scope.defaults,
            definition.label,
            definition.location,
            definition.origin,
        )
        for definition in definitions
        if definition.scope is not None
    ]
    uses.extend(
        _ScopeUse(
            declaration.fac_py.relative,
            declaration.parts[:-1],
            declaration.defaults[:-1],
            group.label,
            group.location,
            group.origin,
        )
        for declaration, group in zip(group_declarations, groups, strict=True)
        if len(declaration.parts) > 1
    )
    return uses


def _map_scopes(
    fac_pys: tuple[FacPy, ...], uses: list[_ScopeUse], errors: list[Diagnostic]
) -> dict[str, ScopeEntry]:
    """Return each scope by target: each directory holding a fac.py, and each directory holding one of those, then each fac.Scope a definition or group lies in, and each scope holding it, under its fac.py's directory scope, or in a directory giving no name part, under its fac.py's path. A directory scope and scope values of one name are one scope. Fail scope values of one name that disagree on default=."""
    scopes: dict[str, ScopeEntry] = {}
    for fac_py in fac_pys:
        parts = fac_py.scope or ()
        for end in range(1, len(parts) + 1):
            name = join_name(parts[:end])
            scopes.setdefault(
                name, ScopeEntry(name, False, fac_py.relative, Location(fac_py.path, 1, 1))
            )
    directory_scopes = {fac_py.relative: fac_py.scope for fac_py in fac_pys}
    first_values: dict[str, tuple[bool, _ScopeUse]] = {}
    conflicting: set[str] = set()
    for use in uses:
        directory = directory_scopes[use.fac_py]
        for end, is_default in enumerate(use.defaults, 1):
            name = calc_target(use.fac_py, directory, join_name(use.parts[:end]))
            first = first_values.get(name)
            if first is None:
                first_values[name] = (is_default, use)
                new = ScopeEntry(name, is_default, use.member, use.location)
                scopes[name] = scopes.get(name, new)._replace(is_default=is_default)
            elif first[0] != is_default and name not in conflicting:
                conflicting.add(name)
                errors.append(_build_default_conflict(name, first, (is_default, use)))
    return scopes


def _build_default_conflict(
    name: str, first: tuple[bool, _ScopeUse], second: tuple[bool, _ScopeUse]
) -> Diagnostic:
    notes = tuple(
        Note(use.location, f"{use.member} holds one given default={is_default}")
        for is_default, use in (first, second)
    )
    return diagnose(second[1], f"fac.Scope values named {name} disagree on default=", notes)


def _validate_names(
    by_target: dict[str, list[Definition]], scopes: dict[str, ScopeEntry], errors: list[Diagnostic]
) -> None:
    """Fail definitions sharing a target, but for rules that run one function, and a definition named as a scope is. `by_target` maps each Definition.target to its definitions."""
    for name, group in by_target.items():
        scope = scopes.get(name)
        if scope is not None:
            errors.append(_build_scope_clash(group[0], scope))
        first_by_fn: dict[Callable[..., object], Definition] = {}
        for definition in group:
            first_by_fn.setdefault(definition.fn, definition)
        clashing = (
            list(first_by_fn.values())
            if len(first_by_fn) > 1
            else [definition for definition in group if definition.is_task]
        )
        if len(clashing) < 2:
            continue
        notes = tuple(
            Note(definition.location, f"{definition.label} is defined here")
            for definition in clashing
        )
        if len({(definition.location, definition.origin) for definition in clashing}) == 1:
            notes = (Note(clashing[0].location, "give each row its own fac.Scope"),)
        errors.append(
            diagnose(
                clashing[0],
                f"{len(clashing)} definitions share the name {name}",
                notes,
            )
        )


def _validate_group_names(
    groups: tuple[Group, ...],
    by_target: dict[str, list[Definition]],
    scopes: dict[str, ScopeEntry],
    errors: list[Diagnostic],
) -> None:
    """Fail a group named as another group, a definition, or a scope is. `by_target` maps each Definition.target to its definitions."""
    first_groups: dict[str, Group] = {}
    for group in groups:
        first = first_groups.setdefault(group.target, group)
        if first is not group:
            note = Note(first.location, f"{first.label} is declared here")
            errors.append(diagnose(group, f"{group.label} is declared twice", (note,)))
            continue
        definitions = by_target.get(group.target)
        if definitions is not None:
            definition = definitions[0]
            note = Note(definition.location, f"{definition.label} is defined here")
            message = f"{group.label} is named as {definition.label}"
            errors.append(diagnose(group, message, (note,)))
        scope = scopes.get(group.target)
        if scope is not None:
            errors.append(_build_scope_clash(group, scope))


def _build_scope_clash(subject: Definition | Group, scope: ScopeEntry) -> Diagnostic:
    """Return the error for `subject` sharing its target with `scope`."""
    note = Note(scope.location, f"{scope.member} lies in the scope {scope.name}")
    return diagnose(subject, f"{subject.label} is named as a scope", (note,))


def _holds_out_dir(context: Context, path: str) -> bool:
    out_key = calc_path_key(context.out_dir)
    key = calc_path_key(path)
    if key == "." and is_outside_root(out_key):
        return False
    return is_within(out_key, key)


def _validate_inputs(
    context: Context,
    definitions: tuple[Definition, ...],
    producers: dict[str, Definition],
    outputs_by_key: dict[str, str],
    related: dict[str, tuple[str, ...]],
    file_store_outputs: dict[str, tuple[str, ...]],
    errors: list[Diagnostic],
) -> None:
    for definition in definitions:
        for path in definition.prerequisites:
            if not definition.is_task and _holds_out_dir(context, path):
                message = f"{definition.label} inputs {path}, which holds the output directory {context.out_dir}, so its content changes on every build"
                errors.append(diagnose(definition, message))
                continue
            if related[path]:
                continue
            if path in definition.inputs and calc_path_key(path) in file_store_outputs:
                continue
            output = outputs_by_key.get(calc_path_key(path))
            if output is not None:
                rule = producers[output]
                message = (
                    f"{definition.label} inputs {path}, which differs only in case from {output}"
                )
                errors.append(
                    diagnose(
                        definition,
                        message,
                        (Note(rule.location, f"{rule.label} outputs {output}"),),
                    )
                )
            elif not os.path.exists(path):
                if context.observed is not None:
                    context.observed.add_absent(path)
                message = (
                    f"{definition.label} inputs {path}, which doesn't exist, and no rule outputs it"
                )
                errors.append(diagnose(definition, message))


def _build_cycle_error(
    definitions: tuple[Definition, ...],
    cycle: tuple[tuple[int, str], ...],
    related: dict[str, tuple[str, ...]],
    file_store_outputs: dict[str, tuple[str, ...]],
) -> Diagnostic:
    """Return the error for `cycle`, which holds each step with the output of the next that orders it after that one."""
    loop = [definitions[step] for step, _ in cycle]
    names = " -> ".join(definition.label for definition in [*loop, loop[0]])
    notes = []
    for index, (definition, (_, output)) in enumerate(zip(loop, cycle, strict=True)):
        rule = loop[(index + 1) % len(loop)]
        if output in rule.virtual_outputs:
            shown = dict(zip(rule.keys, rule.shown_outputs, strict=True))[output]
            edge = f"{definition.label} inputs {shown}, which {rule.label} outputs"
            if output not in definition.virtual_inputs:
                path = next(
                    path
                    for path in definition.inputs
                    if output in file_store_outputs.get(calc_path_key(path), ())
                )
                edge = f"{definition.label} inputs {path}, which holds {shown}, which {rule.label} outputs"
            notes.append(Note(definition.location, edge))
            continue
        path = next(path for path in definition.prerequisites if output in related[path])
        notes.append(Note(definition.location, _describe_edge(definition, path, rule)))
    return diagnose(loop[0], f"dependency cycle: {names}", tuple(notes))


def _describe_edge(definition: Definition, path: str, rule: Definition) -> str:
    if path in rule.outputs:
        return f"{definition.label} inputs {path}, which {rule.label} outputs"
    key = calc_path_key(path)
    holding = next(
        (output for output in rule.outputs if is_within(key, calc_path_key(output))), None
    )
    if holding is not None:
        return (
            f"{definition.label} inputs {path}, which lies in {holding}, which {rule.label} outputs"
        )
    inside = next(output for output in rule.outputs if is_within(calc_path_key(output), key))
    return f"{definition.label} inputs {path}, which holds {inside}, which {rule.label} outputs"
