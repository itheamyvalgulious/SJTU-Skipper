# 完整笔记：知识

## 线性映射及其矩阵表示

### 线性映射的定义

设 $X$、$Y$ 是同一数域上的线性空间．映射 $T:X\to Y$ 称为线性映射，若对任意 $x_1,x_2\in X$ 与数域中任意 $\alpha,\beta$，成立

$$
T(\alpha x_1+\beta x_2)=\alpha T(x_1)+\beta T(x_2).
$$

即 $T$ 同时保持加法与数乘．线性映射也称为线性算子．

### 线性映射与矩阵的一一对应

**定理** 设 $T:\mathbb{R}^n\to\mathbb{R}^m$ 为线性映射，则存在唯一的 $m\times n$ 矩阵 $M$，使

$$
Tx=Mx,\qquad x\in\mathbb{R}^n.
$$

反之，任一 $m\times n$ 矩阵 $M$ 通过 $x\mapsto Mx$ 定义 $\mathbb{R}^n\to\mathbb{R}^m$ 的映射，且该映射线性．因此 $\mathbb{R}^n$ 到 $\mathbb{R}^m$ 的线性映射与 $m\times n$ 阶矩阵一一对应[^matrix-order]．

**证明**[^matrix-correspondence-proof]

::: fill
取 $\mathbb{R}^n$ 的标准基 $e_1,\dots,e_n$，令 $M$ 的第 $j$ 列为 $Te_j$（$j=1,\dots,n$），则 $M$ 是 $m\times n$ 矩阵．任一 $x\in\mathbb{R}^n$ 写成 $x=\sum_{j=1}^n\xi_j e_j$，由 $T$ 的线性，

$$
Tx=\sum_{j=1}^n\xi_j Te_j=Mx.
$$

唯一性：若 $M$、$M'$ 都满足 $Tx=Mx=M'x$（$x\in\mathbb{R}^n$），取 $x=e_j$ 知 $M$ 与 $M'$ 的第 $j$ 列相同，故 $M=M'$．反之若 $Tx=Mx$，则 $T(\alpha x_1+\beta x_2)=M(\alpha x_1+\beta x_2)=\alpha Mx_1+\beta Mx_2=\alpha Tx_1+\beta Tx_2$，故 $T$ 线性．
:::

矩阵表示把抽象的线性映射化为具体的矩阵乘法，从而可用矩阵的秩刻画线性映射的性质（见下一小节）．

### 单射、满射与矩阵的秩

**定理** 设 $T:\mathbb{R}^n\to\mathbb{R}^n$ 为线性映射，$M$ 为对应的 $n$ 阶矩阵[^injective-surjective]．则

$$
T\text{单射}\iff T\text{满射}\iff\operatorname{rank}M=n.
$$

**证明**

(1) 若 $\operatorname{rank}M<n$，齐次方程组 $Mx=0$ 有非零解．等价地，存在 $x_1,x_2\in\mathbb{R}^n$，$x_1\neq x_2$，但 $Mx_1=Mx_2$．令 $x=x_1-x_2$，则 $x\neq 0$ 而 $Mx=0$，即 $Tx=0=T0$，故 $T$ 不是单射．

::: fill
(2) 若 $\operatorname{rank}M=n$，则 $Mx=0$ 只有零解，故 $T$ 是单射；又对任意 $y\in\mathbb{R}^n$，方程组 $Mx=y$ 的系数矩阵满秩，必有解，故 $T$ 是满射．

(3) 若 $T$ 是满射，则 $T(\mathbb{R}^n)=\{Mx:x\in\mathbb{R}^n\}=\mathbb{R}^n$．该像是由 $M$ 的列向量张成的子空间，其维数为 $\operatorname{rank}M$；满射给出该维数等于 $n$，故 $\operatorname{rank}M=n$．
:::

综合 (1) 与 (2) 得「$T$ 单射」与「$M$ 满秩」等价，由 (2) 与 (3) 得「$T$ 满射」与「$M$ 满秩」等价，故三个条件等价．证明用到：$n$ 个未知数的齐次方程组有非零解当且仅当系数矩阵的秩小于 $n$；此时解空间的维数为 $n-\operatorname{rank}M$．该等价性只对定义域与值域维数相同的线性映射成立．

### 去掉线性假设后的反例

**注** 上述矩阵表示以 $T$ 线性为前提，$T$ 不是线性映射时结论未必成立[^translation-example]．例如

$$
Tx=x+c,\qquad c\neq 0,
$$

其中 $c$ 为常向量．此时 $T0=c\neq 0$，而线性映射必把零元映为零元，故 $T$ 不是线性映射；也不存在矩阵 $M$ 使 $Tx=Mx$（否则 $T0=M0=0$，与 $T0=c$ 矛盾）．当 $c=0$ 时 $T$ 是恒等映射，才是线性的．

## 有界线性算子与算子范数

### 算子范数的定义

设 $(X,\|\cdot\|_X)$、$(Y,\|\cdot\|_Y)$ 为赋范空间[^normed-space-term]，$T:X\to Y$ 为线性算子．定义

$$
\|T\|=\sup_{\substack{x\in X\\ x\neq 0}}\frac{\|Tx\|_Y}{\|x\|_X},
$$

称为 $T$ 的算子范数．

上确界只在 $x\neq 0$ 上取：$X$ 是线性空间，必有零元 $x=0$，此时分子、分母同为 $0$，商无意义．分子取的是像在 $Y$ 中的范数，两个空间的范数须用下标区分：$X$ 的范数记 $\|\cdot\|_X$，$Y$ 的范数记 $\|\cdot\|_Y$．

### 有界线性算子

**定义** 设 $T:X\to Y$ 为线性算子．若存在常数 $M>0$，使 $\|T\|\le M$，则称 $T$ 为有界线性算子[^bounded-operator-term]．

按定义，$\|T\|\le M$ 等价于对一切 $x\in X$ 有 $\|Tx\|_Y\le M\|x\|_X$：当 $x\neq 0$ 时由比值的上确界不超过 $M$ 得到，$x=0$ 时两边为零；反之逐点不等式给出每个比值不超过 $M$，故上确界不超过 $M$．

## 算子范数的计算

### 例 1：变上限积分算子

**题目** 设 $a<b$，$X=Y=C[a,b]$，两空间都取范数 $\|f\|_\infty=\max\limits_{a\le t\le b}|f(t)|$．定义

$$
(Tx)(t)=\int_a^t x(s)\,ds,\qquad t\in[a,b].
$$

(1) 说明 $T$ 是 $X$ 到 $Y$ 的映射；(2) 验证 $T$ 是线性映射；(3) 求 $\|T\|$．

**思路** 先由变上限积分的连续性说明 $Tx\in C[a,b]$，线性性由定积分的线性得到．求范数按定义分两步：对任意 $x\neq 0$ 估计 $\|Tx\|_\infty/\|x\|_\infty$ 的上界，得到 $\|T\|$ 的一个上界；再取特殊的 $x$ 使该比值达到这个上界，得到相反方向的不等式．

**解答**

(1) 若 $x\in C[a,b]$，则 $t\mapsto\int_a^t x(s)\,ds$ 在 $[a,b]$ 上连续，故 $Tx\in C[a,b]$．事实上 $Tx$ 在 $[a,b]$ 上可导且 $(Tx)'(t)=x(t)$，即 $Tx\in C^1[a,b]$，比 $C[a,b]$ 的要求更强；值域仍按 $C[a,b]$ 计．

(2) 设 $x_1,x_2\in C[a,b]$，$\alpha,\beta$ 为所讨论数域中的数．该数域可以是复数域，因为 $X$ 作为线性空间其数乘允许复数．对每个 $t\in[a,b]$，

$$
(T(\alpha x_1+\beta x_2))(t)=\int_a^t\bigl(\alpha x_1(s)+\beta x_2(s)\bigr)\,ds=\alpha\int_a^t x_1(s)\,ds+\beta\int_a^t x_2(s)\,ds=\alpha(Tx_1)(t)+\beta(Tx_2)(t),
$$

故 $T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2$，$T$ 是线性映射．

(3)[^example-norm-completion]

::: fill
对 $x\neq 0$ 与任意 $t\in[a,b]$，

$$
|(Tx)(t)|=\left|\int_a^t x(s)\,ds\right|\le\int_a^t|x(s)|\,ds\le\int_a^t\|x\|_\infty\,ds=(t-a)\|x\|_\infty\le(b-a)\|x\|_\infty.
$$

右端与 $t$ 无关，对 $t$ 取最大值得 $\|Tx\|_\infty\le(b-a)\|x\|_\infty$，故 $\|T\|\le b-a$．

取 $x\equiv 1$，则 $\|x\|_\infty=1$，$(Tx)(t)=t-a$，$\|Tx\|_\infty=b-a$，于是 $\|T\|\ge b-a$．

综上 $\|T\|=b-a$．
:::

## 脚注

[^matrix-order]: 板书 1200 s 处把对应矩阵记作「$n\times m$ 阶矩□」．由 $T:\mathbb{R}^n\to\mathbb{R}^m$、$Tx=Mx$ 且 $x\in\mathbb{R}^n$ 可知 $M$ 有 $m$ 行 $n$ 列，正文按标准记法写作 $m\times n$．

[^matrix-correspondence-proof]: 讲授 1140–1180 s 称「这里我就不证了」，只口述取基向量的像这一想法；正文按该思路补全存在性、唯一性与逆命题的证明．

[^injective-surjective]: 板书 1200 s 处该行只剩「定理 $\mathbb{R}^n$ 上的线性映射 $T$ 是□」，讲授 1220–1320 s 的陈述与充分性部分严重残缺（原话如「切子域」「记忆 $r$ 的记忆」无法还原）；正文补全为「单射、满射均等价于矩阵满秩」并写出完整证明．

[^translation-example]: 讲授 1360–1380 s 给出 $Tx=x+c$ 的例子，并强调 $c$ 等于 $0$ 时它才是线性的；板书未记录此例，正文据此整理．

[^normed-space-term]: 讲授中的「傅氏空间」为「赋范空间」的识别错误，正文统一用「赋范空间」．

[^bounded-operator-term]: 讲授 1520 s 识别为「有界列」，与算子范数的上下文不符，应为「有界线性算子」．

[^example-norm-completion]: 例 1 的范数计算由正文按算子范数定义补全；所用工具为积分绝对值不等式 $\left|\int_a^t x\right|\le\int_a^t|x|$ 与 $\|x\|_\infty$ 的定义，并取 $x\equiv 1$ 达到上界．
