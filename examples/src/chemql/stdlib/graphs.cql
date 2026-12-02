// graphs — Graph algorithms. A graph is a dictionary of node: neighbours, e.g. {"a": ["b"]}, or with weights {"a": {"b": 2}}. (ChemQL standard library)

[[[
def _gr_adjacency(graph):
    if not isinstance(graph, dict):
        raise ValueError("graph must be a dictionary of node: neighbours.")
    adjacency = {}
    for node, neighbours in graph.items():
        adjacency.setdefault(node, {})
        items = neighbours.items() if isinstance(neighbours, dict) else [(n, 1) for n in neighbours]
        for neighbour, weight in items:
            adjacency[node][neighbour] = weight
            adjacency.setdefault(neighbour, {})
    return adjacency

def _gr_edges_to_graph(edges, directed=False):
    """Build a graph from [from, to] or [from, to, weight] edges."""
    graph = {}
    for edge in edges:
        if len(edge) not in (2, 3):
            raise ValueError("Each edge must be [from, to] or [from, to, weight].")
        a, b = edge[0], edge[1]
        weight = edge[2] if len(edge) == 3 else 1
        graph.setdefault(a, {})[b] = weight
        graph.setdefault(b, {})
        if not directed:
            graph[b][a] = weight
    return graph

def _gr_nodes(graph):
    """All nodes of a graph."""
    return list(_gr_adjacency(graph))

def _gr_edge_count(graph, directed=True):
    """Number of edges (set directed to false to count each two-way link once)."""
    adjacency = _gr_adjacency(graph)
    total = sum(len(n) for n in adjacency.values())
    return total if directed else total // 2

def _gr_neighbors(graph, node):
    """Nodes reachable from a node in one step."""
    adjacency = _gr_adjacency(graph)
    if node not in adjacency:
        raise ValueError("Unknown node: " + str(node))
    return list(adjacency[node])

def _gr_degree(graph, node):
    """Number of edges leaving a node."""
    return len(_gr_neighbors(graph, node))

def _gr_bfs(graph, start):
    """Nodes in breadth-first order from a start node."""
    adjacency = _gr_adjacency(graph)
    if start not in adjacency:
        raise ValueError("Unknown node: " + str(start))
    seen, order, queue = {start}, [], [start]
    while queue:
        node = queue.pop(0)
        order.append(node)
        for neighbour in adjacency[node]:
            if neighbour not in seen:
                seen.add(neighbour)
                queue.append(neighbour)
    return order

def _gr_dfs(graph, start):
    """Nodes in depth-first order from a start node."""
    adjacency = _gr_adjacency(graph)
    if start not in adjacency:
        raise ValueError("Unknown node: " + str(start))
    seen, order, stack = set(), [], [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        for neighbour in reversed(list(adjacency[node])):
            if neighbour not in seen:
                stack.append(neighbour)
    return order

def _gr_shortest_path(graph, start, goal):
    """Fewest-step path from start to goal, or None."""
    adjacency = _gr_adjacency(graph)
    for node in (start, goal):
        if node not in adjacency:
            raise ValueError("Unknown node: " + str(node))
    parent, queue = {start: None}, [start]
    while queue:
        node = queue.pop(0)
        if node == goal:
            path = []
            while node is not None:
                path.append(node)
                node = parent[node]
            return path[::-1]
        for neighbour in adjacency[node]:
            if neighbour not in parent:
                parent[neighbour] = node
                queue.append(neighbour)
    return None

def _gr_dijkstra(graph, start, goal):
    """Cheapest weighted path: returns distance and path, or None if unreachable."""
    import heapq
    adjacency = _gr_adjacency(graph)
    for node in (start, goal):
        if node not in adjacency:
            raise ValueError("Unknown node: " + str(node))
    if any(w < 0 for n in adjacency.values() for w in n.values()):
        raise ValueError("Weights must not be negative.")
    best, parent, counter = {start: 0}, {start: None}, 0
    heap = [(0, counter, start)]
    done = set()
    while heap:
        distance, _, node = heapq.heappop(heap)
        if node in done:
            continue
        done.add(node)
        if node == goal:
            path = []
            while node is not None:
                path.append(node)
                node = parent[node]
            return {"distance": distance, "path": path[::-1]}
        for neighbour, weight in adjacency[node].items():
            candidate = distance + weight
            if neighbour not in best or candidate < best[neighbour]:
                best[neighbour] = candidate
                parent[neighbour] = node
                counter += 1
                heapq.heappush(heap, (candidate, counter, neighbour))
    return None

def _gr_topological_sort(graph):
    """Order nodes so every edge points forward (error if there is a cycle)."""
    adjacency = _gr_adjacency(graph)
    indegree = {node: 0 for node in adjacency}
    for neighbours in adjacency.values():
        for neighbour in neighbours:
            indegree[neighbour] += 1
    ready = [n for n, d in indegree.items() if d == 0]
    order = []
    while ready:
        node = ready.pop(0)
        order.append(node)
        for neighbour in adjacency[node]:
            indegree[neighbour] -= 1
            if indegree[neighbour] == 0:
                ready.append(neighbour)
    if len(order) != len(adjacency):
        raise ValueError("Graph has a cycle.")
    return order

def _gr_has_cycle(graph):
    """True if a directed graph contains a cycle."""
    try:
        _gr_topological_sort(graph)
        return False
    except ValueError:
        return True

def _gr_connected_components(graph):
    """Groups of nodes that are linked to each other (edges treated as two-way)."""
    adjacency = _gr_adjacency(graph)
    undirected = {node: set(neighbours) for node, neighbours in adjacency.items()}
    for node, neighbours in adjacency.items():
        for neighbour in neighbours:
            undirected[neighbour].add(node)
    seen, groups = set(), []
    for node in adjacency:
        if node in seen:
            continue
        group, stack = [], [node]
        seen.add(node)
        while stack:
            current = stack.pop()
            group.append(current)
            for neighbour in undirected[current]:
                if neighbour not in seen:
                    seen.add(neighbour)
                    stack.append(neighbour)
        groups.append(sorted(group, key=lambda n: list(adjacency).index(n)))
    return groups

def _gr_is_connected(graph):
    """True if all nodes belong to one connected group."""
    return len(_gr_connected_components(graph)) <= 1
]]]

public func edges_to_graph{edges, directed=False}
    return _gr_edges_to_graph(edges, directed)
endfunc

public func nodes{graph}
    return _gr_nodes(graph)
endfunc

public func edge_count{graph, directed=True}
    return _gr_edge_count(graph, directed)
endfunc

public func neighbors{graph, node}
    return _gr_neighbors(graph, node)
endfunc

public func degree{graph, node}
    return _gr_degree(graph, node)
endfunc

public func bfs{graph, start}
    return _gr_bfs(graph, start)
endfunc

public func dfs{graph, start}
    return _gr_dfs(graph, start)
endfunc

public func shortest_path{graph, start, goal}
    return _gr_shortest_path(graph, start, goal)
endfunc

public func dijkstra{graph, start, goal}
    return _gr_dijkstra(graph, start, goal)
endfunc

public func topological_sort{graph}
    return _gr_topological_sort(graph)
endfunc

public func has_cycle{graph}
    return _gr_has_cycle(graph)
endfunc

public func connected_components{graph}
    return _gr_connected_components(graph)
endfunc

public func is_connected{graph}
    return _gr_is_connected(graph)
endfunc
