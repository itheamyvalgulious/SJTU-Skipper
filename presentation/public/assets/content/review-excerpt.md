<!-- 摘自 data/agent/users/1/courses/98447/phases/semester/note_semester_review.md 第 442–454 行（3.7 中国剩余定理） -->
### 3.7 中国剩余定理

**定理（CRT）**：$m_1,\dots,m_k$ 两两互素，$m=m_1\cdots m_k$。同余方程组
$$x\equiv b_j\pmod{m_j},\quad 1\le j\le k$$
有**唯一解**（模 $m$）：
$$x\equiv\sum_{j=1}^kM_jM_j'b_j\pmod m,$$
其中 $m_jM_j=m$，$M_jM_j'\equiv1\pmod{m_j}$。

**证**：唯一性：$c_1\equiv c_2\pmod{m_j}$（$\forall j$）$\Rightarrow c_1\equiv c_2\pmod m$（3.1 节定理）。充分性：$i\ne j$ 时 $m_j\mid M_i$，故 $\sum_i M_iM_i'b_i\equiv M_jM_j'b_j\equiv b_j\pmod{m_j}$。

**例 1**：$x\equiv2\pmod{163}$，$x\equiv3\pmod{519}$。$(163,519)=1$，模 $163\times519=84597$ 唯一解。Euclid 算法：$\bar{163}=121\pmod{519}$，$\bar{519}=125\pmod{163}$。$x\equiv125\times519\times2+121\times163\times3=188919\equiv19725\pmod{84597}$。

**例 2**：$x\equiv7\pmod{24}$，$x\equiv3\pmod{20}$。$(24,20)\neq1$，转化为 $x\equiv7\pmod8$，$x\equiv7\pmod3$，$x\equiv3\pmod4$，$x\equiv3\pmod5$。$x\equiv7\pmod8$ 蕴含 $x\equiv3\pmod4$，只需解 $x\equiv7\pmod8$，$x\equiv7\pmod3$，$x\equiv3\pmod5$。$x\equiv(-1)\times15\times7+1\times40\times7+(-1)\times24\times3=103\pmod{120}$。
