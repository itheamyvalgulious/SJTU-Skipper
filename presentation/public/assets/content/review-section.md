<!-- 学期复习总纲节选：data/agent/users/1/courses/98447/phases/semester/note_semester_review.md 第 429–455 行（3.6–3.7 节） -->
<!-- 由 ui-pages worker 复制，全文只读；阅读器页面（src/ui/pages/review-doc.ts）渲染此片段。 -->

### 3.6 一次同余方程

**定理**：$ax+b\equiv0\pmod m$（$m\nmid a$）有解 $\iff(a,m)\mid b$。有解时**解数 $=(a,m)$**，所有解为
$$x\equiv x_0-\frac{m}{(a,m)}t\pmod m,\quad t\in\mathbb Z,$$
$x_0$ 为任一特解。

**定义（$a$ 模 $m$ 的逆）**：$(a,m)=1$ 时，$ax\equiv1\pmod m$ 的唯一解 $x\equiv\bar a\pmod m$，记 $\bar a$ 或 $a^{-1}$。$(a,m)=1$ 时常把 $ax\equiv b\pmod m$ 的唯一解记为 $\frac ba$（分数运算与同余运算统一）。

**例**：
- $4x+6\equiv0\pmod{11}$：$(4,11)=1\mid6$，$x\equiv4\pmod{11}$（解数 1）；
- $6x-9\equiv0\pmod{18}$：$(6,18)=6\nmid9$，无解；
- $4x^2+27x-7\equiv0\pmod{15}$：$x\equiv-7,-2,-1,4\pmod{15}$（解数 4）。

### 3.7 中国剩余定理

**定理（CRT）**：$m_1,\dots,m_k$ 两两互素，$m=m_1\cdots m_k$。同余方程组
$$x\equiv b_j\pmod{m_j},\quad 1\le j\le k$$
有**唯一解**（模 $m$）：
$$x\equiv\sum_{j=1}^kM_jM_j'b_j\pmod m,$$
其中 $m_jM_j=m$，$M_jM_j'\equiv1\pmod{m_j}$。

**证**：唯一性：$c_1\equiv c_2\pmod{m_j}$（$\forall j$）$\Rightarrow c_1\equiv c_2\pmod m$（3.1 节定理）。充分性：$i\ne j$ 时 $m_j\mid M_i$，故 $\sum_i M_iM_i'b_i\equiv M_jM_j'b_j\equiv b_j\pmod{m_j}$。

**例 1**：$x\equiv2\pmod{163}$，$x\equiv3\pmod{519}$。$(163,519)=1$，模 $163\times519=84597$ 唯一解。Euclid 算法：$\bar{163}=121\pmod{519}$，$\bar{519}=125\pmod{163}$。$x\equiv125\times519\times2+121\times163\times3=188919\equiv19725\pmod{84597}$。

**例 2**：$x\equiv7\pmod{24}$，$x\equiv3\pmod{20}$。$(24,20)\neq1$，转化为 $x\equiv7\pmod8$，$x\equiv7\pmod3$，$x\equiv3\pmod4$，$x\equiv3\pmod5$。$x\equiv7\pmod8$ 蕴含 $x\equiv3\pmod4$，只需解 $x\equiv7\pmod8$，$x\equiv7\pmod3$，$x\equiv3\pmod5$。$x\equiv(-1)\times15\times7+1\times40\times7+(-1)\times24\times3=103\pmod{120}$。

