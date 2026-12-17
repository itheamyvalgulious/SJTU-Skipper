# 线性赋范空间上的微分学

# 赋范空间与 Banach 空间

## 背景与动机

前面几讲研究了度量空间上的映射，重点是其上的连续映射及其性质；这一部分也是一门课接下来的重点。连续映射的性质是本章「赋范空间上的连续函数」的主要内容。学完连续性之后，通常要进入微分学：本课的任务是把数学分析中「可微/可导」的概念推广到线性赋范空间上。

与度量空间相比，赋范空间结构更强，因为**范数可以诱导度量**，所以赋范空间一定是度量空间。相应地，连续性、收敛性等度量意义上的概念都可在此使用。

## 记号

设 $X$ 是线性空间（线性赋范空间中）。记 $\|\cdot\|$ 为 $X$ 上的范数，即一个函数 $\|\cdot\|: X\to \mathbb{R}$ 满足范数公理：

1. 非负性：$\|x\|\ge 0$，且 $\|x\|=0 \iff x=0$；
2. 正齐性：$\|\alpha x\|=|\alpha|\,\|x\|$（对任意标量 $\alpha$）；
3. 三角不等式：$\|x+y\|\le \|x\|+\|y\|$。

范数诱导度量 $d(x,y)=\|x-y\|$，从而使 $X$ 成为度量空间。

<!-- skipper:block id="b01" kind="theorem" -->

## b01 赋范空间与 Banach 空间的定义

设 $X$ 为线性空间（数域上的线性空间）。在 $X$ 上定义范数 $\|\cdot\|$，满足以下三条性质：

1. $\|x\|\ge 0$，且 $\|x\|=0$ 当且仅当 $x=0$；
2. $\|\alpha x\|=|\alpha|\,\|x\|$；
3. $\|x+y\|\le \|x\|+\|y\|$。

则 $(X,\|\cdot\|)$ 称为**赋范空间**。

由于范数可以诱导度量 $d(x,y)=\|x-y\|$，赋范空间是度量空间的特殊情形，范数诱导的度量意义下的收敛、连续等概念均有意义。

**完备的赋范空间称为 Banach 空间**。更准确地说：若赋范空间 $(X,\|\cdot\|)$ 关于由范数诱导的度量是完备的（即其中的每个 Cauchy 列都收敛），则称它为 Banach 空间。

> 说明：完备性是在范数所诱导的度量意义下讨论的。

<!-- /skipper:block -->

<!-- skipper:block id="b02" kind="theorem" -->

## b02 范数的连续性

范数本身是一个映射 $\|\cdot\|:X\to\mathbb{R}$，它是连续的。

具体地，若 $x_n\to x_0$（在 $X$ 中按范数收敛，即 $\|x_n-x_0\|\to 0$），则 $\|x_n\|\to\|x_0\|$。

其依据是范数的反方向三角不等式：
$$
\bigl|\|x_n\|-\|x_0\|\bigr|\le \|x_n-x_0\| .
$$
于是 $\|x_n-x_0\|\to 0$ 立刻推出 $\bigl|\|x_n\|-\|x_0\|\bigr|\to 0$。

> 结论：范数 $\|\cdot\|$ 是 $X$ 到 $\mathbb{R}$ 的连续映射。

<!-- /skipper:block -->

<!-- skipper:block id="b03" kind="example" -->

## b03 欧氏空间 $\mathbb{R}^n$ 的范数

$\mathbb{R}^n$ 上定义欧氏范数
$$
\|x\|=\sqrt{\sum_{i=1}^n x_i^2},\qquad x=(x_1,\dots,x_n)\in\mathbb{R}^n .
$$
它满足范数三条公理，（特别是三角形不等式，即通常的三角不等式）。因此 $(\mathbb{R}^n,\|\cdot\|)$ 是赋范空间；又因 $\mathbb{R}^n$ 按此范数诱导的度量完备，所以 $(\mathbb{R}^n,\|\cdot\|)$ 是 Banach 空间。

（本课中欧氏范数的三角不等式作为已知结论直接使用，不重复验证。）

<!-- /skipper:block -->

<!-- skipper:block id="b04" kind="theorem" -->

## b04 线性映射与矩阵的对应

设 $T:X\to Y$ 是一个线性映射，即满足
$$
T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2,\qquad \forall x_1,x_2\in X,\ \forall \alpha,\beta\in\mathbb{R},
$$
则称 $T$ 为**线性映射**。

当 $X=\mathbb{R}^n$、$Y=\mathbb{R}^m$ 时，线性映射与 $n\times m$ 阶矩阵一一对应：任意线性映射都可由一个矩阵表示，映射本身即为矩阵乘法。

> 在一般赋范空间 $X,Y$ 上，线性映射是线性空间间的结构保持映射；在有限维欧氏空间情形则退化为熟悉的矩阵乘法。

<!-- /skipper:block -->

<!-- skipper:block id="b05" kind="theorem" -->

## b05 线性映射单射的充要条件

$\mathbb{R}^n$ 上的线性映射 $T:\mathbb{R}^n\to\mathbb{R}^m$ 是单射当且仅当 $T$ 对应的矩阵是**满秩**的（即其值域为 $\mathbb{R}^m$）。

即：$T$ 为单射 $\iff$ $\mathrm{Ran}(T)=\mathbb{R}^m$（矩阵列满秩 / 量纲等于维数）。

直观解释：若矩阵满秩，则不同向量经 $T$ 作用后得到的像不同；若不满秩，则存在非零向量被映到零向量，从而 $T$ 不是单射。

<!-- /skipper:block -->

<!-- skipper:block id="b06" kind="remark" -->

## b06 非线性映射的注记

若 $T$ 不是线性映射，则上述关于「矩阵对应」与「单射充要条件」的结论不成立：非线性映射不能由矩阵乘法表示，也不具备与矩阵秩相关的单射判别准则。这一注记说明线性性是上述代数结构的核心假设，也为后面引入 Fréchet 导数时「用线性映射局部逼近非线性映射」的做法做铺垫。

<!-- /skipper:block -->

<!-- skipper:block id="b07" kind="theorem" -->

## b07 算子范数的定义

设 $(X,\|\cdot\|_X)$ 与 $(Y,\|\cdot\|_Y)$ 是两个赋范空间，$T:X\to Y$ 是线性算子（线性映射）。

**有界线性算子**：若存在 $M>0$，使得对一切 $x\in X$，
$$
\|Tx\|_Y \le M\|x\|_X,
$$
则称 $T$ 为**有界线性算子**。

**算子范数**定义为
$$
\|T\|=\sup_{\substack{x\in X\\ x\neq 0}}\frac{\|Tx\|_Y}{\|x\|_X}
=\sup_{\substack{x\in X\\ \|x\|_X=1}}\|Tx\|_Y.
$$
$T$ 是有界线性算子的充分必要条件是该上确界有限，即 $\|T\|<+\infty$。

**基本不等式**：对一切 $x\in X$，
$$
\|Tx\|_Y\le \|T\|\cdot\|x\|_X .
$$
这是算子范数最重要的用途，也是后续估计的常用工具。

记号：用 $L(X,Y)$ 表示从 $X$ 到 $Y$ 的有界线性算子全体。

<!-- /skipper:block -->

<!-- skipper:block id="b08" kind="example" -->

## b08 积分算子范数的计算（一）

**【积分算子】**：在 $C[a,b]$ 上定义算子
$$
T x = \int_a^t x(s)\,ds,
$$
即 $Tx$ 为关于自变量 $t$ 的变上限积分函数。

- 空间：$X=C[a,b]$，取无穷范数 $\|x\|_\infty=\max_{a\le t\le b}|x(t)|$；$Y=C[a,b]$ 同取无穷范数。
- 线性性：积分满足线性，故 $T$ 是线性算子。
- 有界性估计：
  $$
  \|Tx\|_\infty=\max_{a\le t\le b}\left|\int_a^t x(s)\,ds\right|
  \le \max_{a\le t\le b}\int_a^t |x(s)|\,ds
  \le \max_{a\le t\le b} \left(|x|_\infty \int_a^t ds\right)
  = \|x\|_\infty (b-a).
  $$
  于是 $\|T\|\le b-a$。

**【下界（取特殊 $x$）】**：取 $x(t)\equiv 1$，则 $\|x\|_\infty=1$，而
$$
\|Tx\|_\infty = \max_{a\le t\le b}(t-a)=b-a.
$$
因此 $\|T\|\ge b-a$。

**【结论】**：综合得
$$
\boxed{\|T\|=b-a}.
$$

例题结构小结（求算子范数的两步法）：

1. 上界：对一切 $\|x\|\neq 0$ 估计 $\|Tx\|/\|x\|\le$ 某常数。
2. 下界：构造一个（或一列）单位范数的 $x$ 使比值达到该常数（或趋于该常数），说明上确界无法更小。

<!-- /skipper:block -->

<!-- skipper:block id="b09" kind="example" -->

## b09 积分算子范数的计算（二）

**题目**：空间不变，仍取
$$
X=C[a,b],\quad Y=C[a,b],
$$
但值域空间 $Y$ 的范数改为 $\|\cdot\|_1$：
$$
\|y\|_1=\int_a^b |y(t)|\,dt,
$$
即 $T:C[a,b]\to C[a,b]$（源空间无穷范数，值空间 $L^1$ 范数），$Tx=\int_a^t x(s)\,ds$。求算子范数。

**【上界估计】**：
$$
\|Tx\|_1=\int_a^b \left|\int_a^t x(s)\,ds\right|\,dt
\le \int_a^b \int_a^t |x(s)|\,ds\,dt
\le \|x\|_\infty \int_a^b (t-a)\,dt
= \|x\|_\infty \cdot \frac{(b-a)^2}{2}.
$$
故
$$
\|T\|\le \frac{(b-a)^2}{2}.
$$

**【下界（取特殊 $x$）】**：取 $x(t)\equiv 1$，则 $\|x\|_\infty=1$，而
$$
\|Tx\|_1=\int_a^b (t-a)\,dt=\frac{(b-a)^2}{2}.
$$
因此 $\|T\|\ge \frac{(b-a)^2}{2}$。

**【结论】**：
$$
\boxed{\|T\|=\frac{(b-a)^2}{2}}.
$$

> 注：对比 b08，同一算子因值空间的范数不同（无穷范数 vs $L^1$ 范数），算子范数也不同。这说明**算子范数与两端空间的范数选取密切相关**。

<!-- /skipper:block -->

<!-- skipper:block id="b10" kind="theorem" -->

## b10 有界线性算子空间的完备性

**定理**：设 $X,Y$ 是赋范空间，$Y$ 是 Banach 空间，则 $L(X,Y)$（从 $X$ 到 $Y$ 的有界线性算子全体，配算子范数 $\|\cdot\|$）也是 Banach 空间。

换言之，**若目标空间 $Y$ 完备，则算子空间 $L(X,Y)$ 也完备**。

<!-- /skipper:block -->

<!-- skipper:block id="b11" kind="proof" -->

## b11 L(X,Y) 完备性的证明

**证明**：取 $L(X,Y)$ 中的基本列（Cauchy 列）$\{T_n\}_{n=1}^{+\infty}$，即
$$
\forall \varepsilon>0,\ \exists N\in\mathbb{N}_+,\ \text{s.t.}\ \forall n,m>N\text{ 有 } \|T_n-T_m\|<\varepsilon .
$$
欲证：存在 $T\in L(X,Y)$，使得 $\|T_n-T\|\to 0\ (n\to+\infty)$。

**第 1 步（逐点定义 $T$）**：对任意固定的 $x\in X$，由基本不等式
$$
\|T_n x-T_m x\|_Y\le \|T_n-T_m\|\,\|x\|_X < \varepsilon \|x\|_X ,
$$
故 $\{T_n x\}$ 是 $Y$ 中的 Cauchy 列。因 $Y$ 是 Banach 空间（完备），$\{T_n x\}$ 收敛。定义
$$
Tx := \lim_{n\to+\infty} T_n x \in Y .
$$

**第 2 步（$T$ 线性）**：对任意 $\alpha,\beta\in\mathbb{R}$，$x_1,x_2\in X$，
$$
T(\alpha x_1+\beta x_2)
=\lim_n T_n(\alpha x_1+\beta x_2)
=\lim_n \bigl(\alpha T_n x_1+\beta T_n x_2\bigr)
=\alpha Tx_1+\beta Tx_2 .
$$
故 $T$ 是线性映射。

**第 3 步（$T$ 有界）**：因 $\{T_n\}$ 基本列，故有界：存在 $N_0$ 使对一切 $n$，$\|T_n\|\le M$（对充分大的 $n$ 有 $\|T_n-T_{N_0}\|<1$，再由三角不等式）。
于是对一切 $x\in X$，
$$
\|Tx\|_Y=\lim_n \|T_n x\|_Y \le M\|x\|_X ,
$$
故 $T\in L(X,Y)$（有界线性算子）。

**第 4 步（$\|T_n-T\|\to 0$）**：对 $n>N$，已在第 1 步得
$$
\|T_n x-T_m x\|_Y<\varepsilon\|x\|_X .
$$
令 $m\to+\infty$，得
$$
\|T_n x-T x\|_Y = \|T_n x-\lim_m T_m x\|_Y \le \varepsilon\|x\|_X ,
$$
即 $\|T_n-T\|\le\varepsilon$。故 $\|T_n-T\|\to 0$，Cauchy 列收敛。

**结论**：$L(X,Y)$ 的每个 Cauchy 列收敛于 $L(X,Y)$ 中的元素，故 $L(X,Y)$ 是 Banach 空间。∎

<!-- /skipper:block -->

<!-- skipper:block id="b12" kind="theorem" -->

## b12 线性算子连续性与有界性等价

**定理**：设 $T:X\to Y$ 是线性算子（$X,Y$ 为赋范空间），则

$$
T\ \text{连续} \quad\iff\quad T\ \text{有界}.
$$

更确切地说，线性算子的连续性与有界性是等价的。

<!-- /skipper:block -->

<!-- skipper:block id="b13" kind="proof" -->

## b13 连续性与有界性等价证明

**证明**：

**"$\Leftarrow$"（有界 $\Rightarrow$ 连续）**：若 $T$ 是有界线性算子，$\|T\|\le M$，则对一切 $x_n,x_0\in X$，
$$
\|Tx_n-Tx_0\|_Y=\|T(x_n-x_0)\|_Y\le \|T\|\,\|x_n-x_0\|_X \le M\|x_n-x_0\|_X .
$$
于是 $x_n\to x_0$ 推出 $Tx_n\to Tx_0$，故 $T$ 连续。

**"$\Rightarrow$"（连续 $\Rightarrow$ 有界）**：反证法。若 $T$ 连续但不是有界算子，则对任意 $n\in\mathbb{N}$，都存在 $x_n\in X$ 使得
$$
\|Tx_n\|_Y \ge n\|x_n\|_X.
$$
（否则若对所有 $x$ 都有 $\|Tx\|_Y<n\|x\|_X$，则 $T$ 就有界。）

于是
$$
\frac{\|Tx_n\|_Y}{n\|x_n\|_X}\ge 1.
$$
由上确界（范数的齐性）：
$$
\left\|T\left(\frac{x_n}{n\|x_n\|_X}\right)\right\|_Y
=\frac{\|Tx_n\|_Y}{n\|x_n\|_X}\ge 1.
$$
而
$$
\left\|\frac{x_n}{n\|x_n\|_X}\right\|_X=\frac{1}{n}\to 0,
$$
即该元素列趋于 $0$。但 $T(0)=0$（线性算子把零元映到零元，因为 $T(0)=T(0)+T(0)$），它的像范数却恒 $\ge 1$，不可能趋于 $0$。这与 $T$ 在 $0$ 处连续（即 $y_n\to 0$ 推出 $Ty_n\to 0$）矛盾。

因此 $T$ 必须是有界算子。∎

> 注：线性算子与一般映射不同。对一般映射，连续性与有界性之间没有必然联系；对线性算子，两者恰好等价。这是赋范空间上线性算子理论的核心事实。

<!-- /skipper:block -->

<!-- skipper:block id="b14" kind="theorem" -->

## b14 Fréchet 导数的定义

设 $X,Y$ 是赋范空间，$E\subset X$ 为开集，$f:E\subset X\to Y$ 是映射（不要求线性）。

若存在有界线性算子 $A\in L(X,Y)$，使得如下展开式成立：

$$
f(x+h)-f(x)=Ah+R(x;h),
$$
其中余项满足高阶小条件
$$
\frac{\|R(x;h)\|_Y}{\|h\|_X}\to 0 \quad (h\to 0),
$$
则称 $f$ 在 $x$ 处 **Fréchet 可微**。

此时称 $A$ 为 $f$ 在 $x$ 处的 **Fréchet 导数**（记为 $Df(x)$、$f'(x)$ 等），它是一个从 $X$ 到 $Y$ 的有界线性算子。

**结构解读**：

- 与数学分析一致：可微性要求「增量 $\Delta f=f(x+h)-f(x)$ 的主部是 $h$ 的线性函数 $Ah$」，余项相对 $\|h\|$ 为高阶小；
- 区别在于自变量增量 $h$ 是 $X$ 中的元素，主部是线性算子作用于 $h$ 而非数乘以 $h$；
- 因此读作：局部上，$f$ 在 $x$ 附近被**线性算子 $A$ 近似**，误差较 $h$ 更快地趋于 0。

<!-- /skipper:block -->

<!-- skipper:block id="b15" kind="example" -->

## b15 非线性积分算子的可微性

**题目**：在 $C[a,b]$ 上定义算子
$$
T x = \int_a^t x(s)^2\,ds,\qquad x(\cdot)\in C[a,b],
$$
即 $T x$ 是 $x^2$ 的变上限积分。验证 $T$ 的 Fréchet 可微性并求其 Fréchet 导数。

**思路（构造增量分解）**：
$$
T(x+h)-Tx
=\int_a^t (x(s)+h(s))^2\,ds-\int_a^t x(s)^2\,ds
=\int_a^t 2x(s)h(s)\,ds+\int_a^t h(s)^2\,ds .
$$

**第 1 步（线性主部 $Ah$）**：取
$$
Ah:=\int_a^t 2x(s)h(s)\,ds .
$$
对固定的 $x$，映射 $h\mapsto\int_a^t 2x(s)h(s)\,ds$ 关于 $h$ 是线性的，且为有界线性算子：
$$
\|Ah\|_\infty \le \left|\int_a^t 2x(s)h(s)\,ds\right|_\infty \le 2\|x\|_\infty\|h\|_\infty (b-a),
$$
故 $A\in L(C[a,b],C[a,b])$。

**第 2 步（余项是高阶小）**：余项
$$
R(x;h):=\int_a^t h(s)^2\,ds
$$
满足
$$
\frac{\|R(x;h)\|_\infty}{\|h\|_\infty}
=\frac{\left\|\int_a^t h(s)^2\,ds\right\|_\infty}{\|h\|_\infty}
\le \frac{\|h\|_\infty^2\,(b-a)}{\|h\|_\infty}
=(b-a)\|h\|_\infty \to 0 \quad(h\to 0).
$$

**第 3 步（结论）**：$T$ 在 $x$ 处 Fréchet 可微，其 Fréchet 导数为
$$
\boxed{(T'(x)h)(t)=\int_a^t 2x(s)h(s)\,ds } .
$$

**要点**：这里「导数」是一个线性算子（对 $x^2$ 求「导」对应作用在增量 $h$ 上为 $\int 2x\,h$），这正是 Fréchet 导数与普通导数结构上的差别在具体例子中的体现。
