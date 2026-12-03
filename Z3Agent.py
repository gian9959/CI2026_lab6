from collections import deque
import z3

from Constants import DIRECTIONS, DIR_LIST, START_POS


class Z3Agent:

    def __init__(self, height=4, width=4, n_pits=3):
        self.height = height
        self.width = width
        self.n_pits = n_pits
        self.cells = [(r, c) for r in range(height) for c in range(width)]

        self.W = {p: z3.Bool(f"w_{p[0]}_{p[1]}") for p in self.cells}
        self.P = {p: z3.Bool(f"p_{p[0]}_{p[1]}") for p in self.cells}
        self.S = {p: z3.Bool(f"s_{p[0]}_{p[1]}") for p in self.cells}
        self.B = {p: z3.Bool(f"b_{p[0]}_{p[1]}") for p in self.cells}

        self.pos = START_POS
        self.dir = DIRECTIONS["right"]
        self.has_arrow = True
        self.wumpus_dead = False
        self.has_gold = False
        self.visited = set()
        self.stench = {}
        self.breeze = {}
        self.no_wumpus = set()
        self.pending_ray = None
        self.plan = deque()
        self.solver = None

    def reset(self):
        self.pos = START_POS
        self.dir = DIRECTIONS["right"]
        self.has_arrow = True
        self.wumpus_dead = False
        self.has_gold = False
        self.visited = set()
        self.stench = {}
        self.breeze = {}
        self.no_wumpus = set()
        self.pending_ray = None
        self.plan = deque()
        self.solver = None

    def act(self, percepts):
        self.observe(percepts)
        if not self.plan:
            self.plan.extend(self.decide(percepts))
        action = self.plan.popleft()
        self.apply(action)
        return action

    def neighbors(self, p):
        out = []
        for d in DIR_LIST:
            q = (p[0] + d[0], p[1] + d[1])
            if 0 <= q[0] < self.height and 0 <= q[1] < self.width:
                out.append(q)
        return out

    def ray(self, p, d):
        cells = []
        q = (p[0] + d[0], p[1] + d[1])
        while 0 <= q[0] < self.height and 0 <= q[1] < self.width:
            cells.append(q)
            q = (q[0] + d[0], q[1] + d[1])
        return cells

    def observe(self, percepts):
        if "scream" in percepts:
            self.wumpus_dead = True
        elif self.pending_ray is not None:
            self.no_wumpus.update(self.pending_ray)
        self.pending_ray = None

        self.visited.add(self.pos)
        if not self.wumpus_dead:
            self.stench[self.pos] = "stench" in percepts
        self.breeze[self.pos] = "breeze" in percepts
        self.has_gold = "has_gold" in percepts

    def build_kb(self):
        s = z3.Solver()

        for p in self.cells:
            if not self.wumpus_dead:
                s.add(self.S[p] == z3.Or(self.W[p], *[self.W[n] for n in self.neighbors(p)]))
            s.add(self.B[p] == z3.Or(*[self.P[n] for n in self.neighbors(p)]))

        if self.wumpus_dead:
            for p in self.cells:
                s.add(z3.Not(self.W[p]))
        else:
            s.add(z3.PbEq([(self.W[p], 1) for p in self.cells], 1))
        s.add(z3.PbEq([(self.P[p], 1) for p in self.cells], self.n_pits))

        for p in self.visited:
            s.add(z3.Not(self.W[p]), z3.Not(self.P[p]))
        if not self.wumpus_dead:
            for p, v in self.stench.items():
                s.add(self.S[p] if v else z3.Not(self.S[p]))
        for p, v in self.breeze.items():
            s.add(self.B[p] if v else z3.Not(self.B[p]))
        for p in self.no_wumpus:
            s.add(z3.Not(self.W[p]))
        return s

    def is_safe(self, p):
        if p in self.visited:
            return True
        self.solver.push()
        self.solver.add(z3.Or(self.W[p], self.P[p]))
        res = self.solver.check()
        self.solver.pop()
        return res == z3.unsat

    def wumpus_surely_in(self, cells):
        if self.wumpus_dead or not cells:
            return False
        self.solver.push()
        self.solver.add(z3.Not(z3.Or(*[self.W[c] for c in cells])))
        res = self.solver.check()
        self.solver.pop()
        return res == z3.unsat

    def bfs(self, start, allowed):
        prev = {start: None}
        q = deque([start])
        while q:
            cur = q.popleft()
            for n in self.neighbors(cur):
                if n in allowed and n not in prev:
                    prev[n] = cur
                    q.append(n)
        return prev

    def path(self, prev, target):
        path = []
        while target is not None:
            path.append(target)
            target = prev[target]
        return path[::-1]

    def turn_actions(self, cur_dir, new_dir):
        diff = (DIR_LIST.index(new_dir) - DIR_LIST.index(cur_dir)) % 4
        return {0: [], 1: ["turn_r"], 2: ["turn_r", "turn_r"], 3: ["turn_l"]}[diff]

    def walk(self, path, d):
        actions = []
        for a, b in zip(path, path[1:]):
            nd = (b[0] - a[0], b[1] - a[1])
            actions += self.turn_actions(d, nd) + ["fwd"]
            d = nd
        return actions, d

    def decide(self, percepts):
        self.solver = self.build_kb()

        if "glitter" in percepts and not self.has_gold:
            return ["grab"]

        safe = {p for p in self.cells if self.is_safe(p)}
        prev = self.bfs(self.pos, safe)

        if self.has_gold:
            return self.go_home(prev)

        # explore nearest safe square
        frontier = [p for p in prev if p not in self.visited]
        if frontier:
            target = min(frontier, key=lambda p: len(self.path(prev, p)))
            return self.walk(self.path(prev, target), self.dir)[0]

        # no safe square - shoot Wumpus
        if self.has_arrow and not self.wumpus_dead:
            for p in sorted(prev, key=lambda p: len(self.path(prev, p))):
                for d in DIR_LIST:
                    if self.wumpus_surely_in(self.ray(p, d)):
                        acts, cur_dir = self.walk(self.path(prev, p), self.dir)
                        return acts + self.turn_actions(cur_dir, d) + ["shoot"]

        # no safe path - return home
        return self.go_home(prev)

    def go_home(self, prev):
        if self.pos == START_POS:
            return ["climb"]
        acts, _ = self.walk(self.path(prev, START_POS), self.dir)
        return acts

    def apply(self, action):
        if action == "fwd":
            self.pos = (self.pos[0] + self.dir[0], self.pos[1] + self.dir[1])
        elif action == "turn_r":
            self.dir = DIR_LIST[(DIR_LIST.index(self.dir) + 1) % 4]
        elif action == "turn_l":
            self.dir = DIR_LIST[(DIR_LIST.index(self.dir) + 3) % 4]
        elif action == "shoot":
            self.has_arrow = False
            self.pending_ray = self.ray(self.pos, self.dir)
