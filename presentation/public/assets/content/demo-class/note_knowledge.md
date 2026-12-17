# 线性赋范空间上的微分学

## 背景与动机

前几讲在度量空间上研究映射，重点是连续映射及其性质；这也是本课程后半段的一个重要内容。上一阶段的主体可概括为「线性赋范空间上的连续函数」。学完连续性之后，一般进入微分学：本课开始线性赋范空间上的微分学，把数学分析中「可微/可导」的概念推广到线性赋范空间上。

与度量空间相比，赋范空间结构更强：范数可以诱导度量，故赋范空间必然是度量空间，度量意义下的收敛、连续等概念均可直接使用。

::: fill
设 $V$ 为线性空间，$\lVert \cdot \rVert$ 为 $V$ 上的范数，则
$$
d(x,y)=\lVert x-y\rVert,\qquad x,y\in V,
$$
定义 $V$ 上的一个度量，因此赋范空间自动是度量空间，度量空间上关于连续映射的结论可直接用于赋范空间。
:::

## 赋范空间与 Banach 空间

### 范数与赋范空间的定义

设 $X$ 为实数域（或复数域）上的线性空间。映射 $\lVert \cdot \rVert:X\to\mathbb{R}$ 若满足以下三条（范数公理）：

1. 正定性：$\lVert x\rVert\ge 0$，且 $\lVert x\rVert=0 \iff x=0$；
2. 齐次性：$\lVert \alpha x\rVert=\lvert\alpha\rvert\,\lVert x\rVert$；
3. 三角不等式：$\lVert x+y\rVert\le \lVert x\rVert+\lVert y\rVert$，

则称 $\lVert \cdot \rVert$ 为 $X$ 上的**范数**，$(X,\lVert\cdot\rVert)$ 称为（线性）**赋范空间**。

由于范数诱导度量 $d(x,y)=\lVert x-y\rVert$，赋范空间是度量空间的特例，收敛、连续等概念均有意义。

### 范数的连续性

范数本身是映射 $\lVert\cdot\rVert:X\to\mathbb{R}$，它是连续的：若 $x_n\to x_0$（即 $\lVert x_n-x_0\rVert\to 0$），则 $\lVert x_n\rVert\to\lVert x_0\rVert$。

依据是范数的反方向三角不等式：

$$
\bigl\lvert\lVert x_n\rVert-\lVert x_0\rVert\bigr\rvert\le \lVert x_n-x_0\rVert\to 0.
$$

立刻推出 $\lVert x_n\rVert\to\lVert x_0\rVert$。[^reversetriangle]

::: fill
该不等式由三角不等式直接推出。对任意 $x,y\in X$，
$$
\lVert x\rVert=\lVert (x-y)+y\rVert\le \lVert x-y\rVert+\lVert y\rVert,
$$
移项得 $\lVert x\rVert-\lVert y\rVert\le \lVert x-y\rVert$；交换 $x$ 与 $y$ 同理得 $\lVert y\rVert-\lVert x\rVert\le \lVert x-y\rVert$，合并即得
$$
\bigl\lvert\lVert x\rVert-\lVert y\rVert\bigr\rvert\le \lVert x-y\rVert .
$$
:::

### Banach 空间

**定义**：完备的赋范空间称为 **Banach 空间**（巴拿赫空间）。

完备性指范数所诱导的度量意义下的完备：赋范空间中每个基本列（Cauchy 列）都收敛于空间中的元素。

### 例子

**例 1**：$\left(\mathbb{R}^n,\ \lVert x\rVert=\sqrt{\sum_{i=1}^n x_i^2}\right)$。欧氏范数满足范数公理，[^eucnorm] 故为赋范空间；$\mathbb{R}^n$ 按此范数完备，故为 Banach 空间。

**例 2**：$C[a,b]$ 配**上确界范数**（无穷范数）。因连续函数在有界闭区间上可取最大值，
$$
\lVert f\rVert_\infty=\sup_{x\in[a,b]}|f(x)|=\max_{x\in[a,b]}|f(x)| .
$$
此范数下 $C[a,b]$ 完备，即 $(C[a,b],\lVert\cdot\rVert_\infty)$ 是 Banach 空间。[^cbabach]

**例 3**：同一函数空间配 $L^1$ 范数：
$$
\lVert f\rVert_1=\int_a^b |f(x)|\,dx ,
$$
这也是一个范数。[^onespace]

## 线性映射与矩阵

### 线性映射的定义

设 $X,Y$ 是线性空间，映射 $T:X\to Y$ 若满足
$$
T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2,\qquad \forall x_1,x_2\in X,\ \forall \alpha,\beta,
$$
则称 $T$ 为**线性映射**（线性算子）。线性映射保持 $X$ 的线性结构：特别地 $T(0)=0$。

### 线性映射与矩阵的一一对应

**定理**：设 $T:\mathbb{R}^n\to\mathbb{R}^m$ 为线性映射，则 $T$ 与一个 $m\times n$ 阶矩阵一一对应：对任意 $x\in\mathbb{R}^n$，
$$
Tx=Mx ,
$$
其中 $M$ 是 $m\times n$ 阶矩阵。[^matrixsize]

**论证思路**：在 $\mathbb{R}^n$ 中取一组基 $e_1,\dots,e_n$。任一 $x\in\mathbb{R}^n$ 可由基唯一线性表示；由线性性，$T(x)$ 完全由基向量的像 $Te_1,\dots,Te_n$ 决定。把每个像写成 $\mathbb{R}^m$ 中的坐标、按列排成 $m\times n$ 矩阵，即得唯一的 $M$。反之，任一 $m\times n$ 矩阵 $M$ 通过 $x\mapsto Mx$ 都确定一个线性映射，故二者一一对应。[^basissketch]

### 单射的充要条件

**定理**：$\mathbb{R}^n$ 上的线性映射 $T:\mathbb{R}^n\to\mathbb{R}^m$ 是单射（一一映射），当且仅当其对应的 $m\times n$ 矩阵 $M$ 列满秩（$\operatorname{rank}M=n$，此时须 $n\le m$）。[^injective]

**证明思路**（课上简述，属常规内容）：

- 若 $T$ 为单射：若 $Mx=0$，则 $Tx=T0$，由单射得 $x=0$，故 $Mx=0$ 只有零解，$M$ 的 $n$ 个列向量线性无关，即 $\operatorname{rank}M=n$；列数不超过行数，故 $n\le m$。
- 若 $M$ 列满秩：$Mx_1=Mx_2$ 时 $M(x_1-x_2)=0$，故 $x_1=x_2$，$T$ 为单射。[^rankproof]

直观上：若矩阵不满秩，则存在非零向量被映为零向量，从而不是单射；满秩则不同向量像不同。

### 注：非线性的仿射映射

**注**：若 $T$ 不是线性映射，上述结论不成立。

例如 $T(x)=x+c$（$c\ne 0$ 为常数项）。它关于 $x$ 是「一次增长」，容易误认为线性；但按定义检验，线性映射须满足 $T(0)=0$，而此处 $T(0)=c\ne 0$，故 $T$ 不是线性映射（它是仿射映射）。[^affine] 因此仿射映射不能套用线性映射的矩阵对应与单射判据。

## 算子范数与有界线性算子

### 记号与动机

设 $(X,\lVert\cdot\rVert_X)$ 与 $(Y,\lVert\cdot\rVert_Y)$ 是两个赋范空间，$T:X\to Y$ 是线性算子。

之所以先引入线性算子，是因为赋范空间上的微分需要它：一元微分中，函数增量可分解为
$$
f(x+h)-f(x)=\text{线性部分}+\text{高阶误差部分},
$$
线性部分为 $f'(x)\cdot h$；在 $\mathbb{R}^n$ 中线性部分是 Jacobi 矩阵乘以自变量增量。到一般赋范空间，线性部分不再是数乘矩阵，而是一个**线性算子**。因此先定义线性算子及其范数，再据此定义赋范空间上的微分。

记 $L(X;Y)$ 为从 $X$ 到 $Y$ 的全体线性算子的集合（引入有界性后，$L(X;Y)$ 表示全体**有界**线性算子）。$L(X;Y)$ 对算子的加法 $(T_1+T_2)x=T_1x+T_2x$ 与数乘 $(\lambda T)x=\lambda(Tx)$ 封闭，存在零元与负元，满足结合律、交换律与分配律，因而是线性空间。

### 算子范数

**定义**：线性算子 $T$ 的**范数**定义为
$$
\lVert T\rVert=\sup_{\substack{x\neq 0\\x\in X}}\frac{\lVert Tx\rVert_Y}{\lVert x\rVert_X} .
$$

该定义只依赖比值 $\dfrac{\lVert Tx\rVert_Y}{\lVert x\rVert_X}$，与 $x$ 的缩放无关，故是良定的；等价地可写为 $\lVert T\rVert=\sup_{\lVert x\rVert_X=1}\lVert Tx\rVert_Y$。

用 $\sup$ 而非 $\max$ 的原因：一般算子不一定存在某个 $x$ 恰好取到该上确界，故定义取上确界；求算子范数也相应地分「上界 + 下界」两步夹逼。

**基本不等式**：由定义直接得到
$$
\lVert Tx\rVert_Y\le \lVert T\rVert\cdot \lVert x\rVert_X,\qquad \forall x\in X .
$$
这是算子范数最常用的性质，是后续一切估计的出发点。

### 有界线性算子

**定义**：若存在 $M>0$，使得 $\lVert T\rVert\le M$（等价于 $\lVert Tx\rVert_Y\le M\lVert x\rVert_X$ 对一切 $x\in X$ 成立），则称 $T$ 为**有界线性算子**。

$T$ 是有界线性算子当且仅当上述上确界有限，即 $\lVert T\rVert<+\infty$。

### $L(X;Y)$ 的赋范空间结构

**命题**：$L(X;Y)$ 对算子范数满足范数公理，从而构成赋范空间（其元素是映射）。

**验证要点**：

1. **非负性与正定性**：$\lVert T\rVert\ge 0$ 显然；若 $\lVert T\rVert=0$，则对每个非零 $x$ 有 $\lVert Tx\rVert_Y=0$，即 $Tx=0$ 对一切 $x$ 成立，$T$ 是零算子（把任何非零元素都映为零）。[^positivity]
2. **数乘性**：对数 $\lambda$，$\lVert \lambda T\rVert=|\lambda|\,\lVert T\rVert$，因 $\lVert (\lambda T)x\rVert_Y=|\lambda|\,\lVert Tx\rVert_Y$，$|\lambda|$ 可提出到上确界外。
3. **三角不等式**：$\lVert T_1+T_2\rVert\le \lVert T_1\rVert+\lVert T_2\rVert$。[^triangleoperator]

::: fill
三角不等式的证明：对任意 $x\ne 0$，
$$
\frac{\lVert (T_1+T_2)x\rVert_Y}{\lVert x\rVert_X}
\le \frac{\lVert T_1x\rVert_Y+\lVert T_2x\rVert_Y}{\lVert x\rVert_X}
\le \lVert T_1\rVert+\lVert T_2\rVert,
$$
第一步用 $Y$ 中范数的三角不等式，第二步用 $\lVert T_ix\rVert_Y\le\lVert T_i\rVert\lVert x\rVert_X$；对 $x$ 取上确界即得。
:::

## 例题：积分算子的范数

设
$$
X=C[a,b],\quad \lVert x\rVert_\infty=\max_{a\le t\le b}|x(t)|,\qquad \lVert y\rVert_1=\int_a^b |y(t)|\,dt,
$$
定义算子
$$
(Tx)(t)=\int_a^t x(s)\,ds,\qquad x\in C[a,b].
$$

- **值域**：$x$ 连续时，$\int_a^t x(s)\,ds$ 作为 $t$ 的函数连续（事实上是 $C^1$ 的），故 $Tx\in C[a,b]$。
- **线性性**：由积分的线性，对 $\alpha,\beta\in\mathbb{R}$ 与 $x_1,x_2\in C[a,b]$，
$$
T(\alpha x_1+\beta x_2)
=\int_a^t \bigl(\alpha x_1(s)+\beta x_2(s)\bigr)\,ds
=\alpha\int_a^t x_1(s)\,ds+\beta\int_a^t x_2(s)\,ds
=\alpha Tx_1+\beta Tx_2,
$$
故 $T$ 是线性算子。

下面分别取不同的值域范数求 $\lVert T\rVert$，说明算子范数依赖两端空间的范数。

### 例 1：值域取无穷范数

$$
T:(C[a,b],\lVert\cdot\rVert_\infty)\to (C[a,b],\lVert\cdot\rVert_\infty).
$$

**上界**：对任意 $x\ne 0$，先估计被积函数再放缩积分：
$$
\left\lvert\int_a^t x(s)\,ds\right\rvert
\le \int_a^t |x(s)|\,ds
\le \max_{a\le s\le b}|x(s)|\int_a^t ds
=\lVert x\rVert_\infty (t-a)
\le \lVert x\rVert_\infty (b-a).
$$
对 $t\in[a,b]$ 取最大值：
$$
\lVert Tx\rVert_\infty=\max_{a\le t\le b}\left\lvert\int_a^t x(s)\,ds\right\rvert
\le (b-a)\lVert x\rVert_\infty .
$$
放缩过程中 $\lVert x\rVert_\infty$ 在比值中约去，上界与 $x$ 无关；由 $\sup$ 的定义即得
$$
\lVert T\rVert\le b-a .
$$

**下界（达到性）**：取 $x(t)\equiv 1$，则 $\lVert x\rVert_\infty=1$，且
$$
(Tx)(t)=\int_a^t 1\,ds=t-a,\qquad \lVert Tx\rVert_\infty=\max_{a\le t\le b}(t-a)=b-a .
$$
比值恰好达到 $b-a$，故 $\lVert T\rVert\ge b-a$。[^reachbound]

**结论**：由上下界夹逼，
$$
\boxed{\lVert T\rVert=b-a.}
$$

### 例 2：值域取 $L^1$ 范数

同一算子、同一无穷范数定义域，值域范数改为 $\lVert\cdot\rVert_1$：
$$
T:(C[a,b],\lVert\cdot\rVert_\infty)\to (C[a,b],\lVert\cdot\rVert_1),
$$
则
$$
\lVert T\rVert=\sup_{x\ne 0}\frac{\lVert Tx\rVert_1}{\lVert x\rVert_\infty}.
$$

**上界**：
$$
\lVert Tx\rVert_1
=\int_a^b \left\lvert\int_a^t x(s)\,ds\right\rvert dt
\le \int_a^b \int_a^t |x(s)|\,ds\,dt
\le \lVert x\rVert_\infty \int_a^b \int_a^t ds\,dt
=\lVert x\rVert_\infty \int_a^b (t-a)\,dt
=\lVert x\rVert_\infty\cdot \frac{(b-a)^2}{2}.
$$
第二步把 $\max_{a\le s\le b}|x(s)|=\lVert x\rVert_\infty$ 提到两个积分号外（放大）；内层积分 $\int_a^t ds=t-a$。故
$$
\lVert T\rVert\le \frac{(b-a)^2}{2}.
$$

**下界（达到性）**：仍取 $x(t)\equiv 1$，则 $\lVert x\rVert_\infty=1$，而
$$
\lVert Tx\rVert_1=\int_a^b |t-a|\,dt=\int_a^b (t-a)\,dt=\frac{(b-a)^2}{2},
$$
比值达到 $\dfrac{(b-a)^2}{2}$，故 $\lVert T\rVert\ge \dfrac{(b-a)^2}{2}$。

**结论**：
$$
\boxed{\lVert T\rVert=\frac{(b-a)^2}{2}.}
$$

[^boardtotal]

### 小结：范数依赖性与两步法

- 同一算子，值域范数由 $\lVert\cdot\rVert_\infty$ 换为 $\lVert\cdot\rVert_1$ 后，$\lVert T\rVert$ 从 $b-a$ 变为 $\dfrac{(b-a)^2}{2}$。**算子范数与两端空间所配备的范数密切相关**。
- 求算子范数的两步法：先**放缩得上界**（先对被积函数取绝对值再放缩、把 $\lVert x\rVert_\infty$ 提出积分并约去），再**取特殊 $x$ 达下界**（本例用常值函数 $x\equiv 1$，对两种范数都能使比值恰好达到常数）。定义中是 $\sup$，不保证存在 $x$ 取到上确界，故必须分「$\le$」与「$\ge$」两段完成夹逼。
- 题目可变化：把值域范数换成 $\lVert\cdot\rVert_1$ 或无穷范数、改变定义域与陪域、更换算子等，结论一般会改变，需重新按两步法计算。

## $L(X;Y)$ 的完备性

**定理**：设 $X$ 为赋范空间，$Y$ 为 Banach 空间，则 $L(X;Y)$ 按算子范数构成 Banach 空间。

**证明**：取 $L(X;Y)$ 中的基本列 $\{T_n\}_{n=1}^{+\infty}$，即
$$
\forall\varepsilon>0,\ \exists N\in\mathbb{N}_+\ \text{s.t.}\ \forall n,m>N\ \text{有}\ \lVert T_n-T_m\rVert<\varepsilon.
$$
要证：存在 $T\in L(X;Y)$ 使 $\lVert T_n-T\rVert\to 0\ (n\to+\infty)$。

**第 1 步（逐点定义 $T$）**。对任意固定的 $x\in X$，由基本不等式
$$
\lVert T_nx-T_mx\rVert_Y\le \lVert T_n-T_m\rVert\,\lVert x\rVert_X,
$$
右端在 $n,m\to\infty$ 时趋于零（$\lVert x\rVert_X$ 是固定常数），故 $\{T_nx\}$ 是 $Y$ 中的基本列。因 $Y$ 是 Banach 空间（完备），$\{T_nx\}$ 收敛。定义
$$
Tx:=\lim_{n\to+\infty}T_nx\in Y .
$$

**第 2 步（$T$ 线性）**。对任意 $\alpha,\beta$ 与 $x_1,x_2\in X$，
$$
T(\alpha x_1+\beta x_2)
=\lim_{n\to\infty}T_n(\alpha x_1+\beta x_2)
=\lim_{n\to\infty}\bigl(\alpha T_nx_1+\beta T_nx_2\bigr)
=\alpha Tx_1+\beta Tx_2,
$$
第二步用每个 $T_n$ 的线性性，第三步用极限的线性性。故 $T$ 是线性映射。若 $T$ 不是线性映射，则根本不属于 $L(X;Y)$，故线性是首要门槛。

**第 3 步（$T$ 有界）**。基本列中取 $\varepsilon=1$，存在 $N_0$ 使 $n>N_0$ 时
$$
\lVert T_n-T_{N_0}\rVert<1 .
$$
由三角不等式，
$$
\lVert T_n\rVert\le \lVert T_n-T_{N_0}\rVert+\lVert T_{N_0}\rVert<1+\lVert T_{N_0}\rVert,\qquad n>N_0.
$$
于是对每个 $x$，利用基本不等式：
$$
\lVert T_nx\rVert_Y\le \lVert T_n\rVert\,\lVert x\rVert_X<(1+\lVert T_{N_0}\rVert)\lVert x\rVert_X .
$$
两边令 $n\to\infty$，由范数的连续性（$\lVert\cdot\rVert$ 连续，故 $\lVert T_nx\rVert_Y\to\lVert Tx\rVert_Y$）：
$$
\lVert Tx\rVert_Y\le (1+\lVert T_{N_0}\rVert)\lVert x\rVert_X .
$$
右端常数与 $x$ 无关，故 $T$ 是有界线性算子，即 $T\in L(X;Y)$。[^boundedstep]

**第 4 步（$\lVert T_n-T\rVert\to 0$）**。任给 $\varepsilon>0$，由基本列性质存在 $N$，对所有 $n,m>N$ 有
$$
\lVert T_nx-T_mx\rVert_Y\le \lVert T_n-T_m\rVert\,\lVert x\rVert_X<\varepsilon\,\lVert x\rVert_X,\qquad \forall x\in X.
$$
固定 $x$ 与 $n>N$，令 $m\to+\infty$：由范数连续性与 $T_mx\to Tx$，
$$
\lVert (T_n-T)x\rVert_Y=\lVert T_nx-Tx\rVert_Y\le \varepsilon\,\lVert x\rVert_X .
$$
对 $x\ne 0$ 除以 $\lVert x\rVert_X$ 再取上确界，按算子范数定义得
$$
\lVert T_n-T\rVert\le \varepsilon,\qquad n>N,
$$
即 $\lVert T_n-T\rVert\to 0$。

综合第 1–4 步，$L(X;Y)$ 中任一基本列均收敛于 $L(X;Y)$ 中的元素，故 $L(X;Y)$ 是 Banach 空间。$\blacksquare$

证明的关键思路：① 逐点让 $T_n$ 在 $X$ 上收敛得到 $T$（点态定义）；② 用「基本列有界」处理算子范数的界，保证 $T$ 有界；③ 把点态收敛升格为算子范数收敛，技巧是「先固定 $x$ 令 $m\to\infty$ 取极限，再对 $x$ 取上确界」。

## 线性算子的连续性

### 连续性的定义

设 $T:(X,\lVert\cdot\rVert_X)\to(Y,\lVert\cdot\rVert_Y)$ 为线性算子。与一般映射一样，可在范数收敛意义下定义连续性：当 $x_n\xrightarrow{X}x_0$（即 $\lVert x_n-x_0\rVert_X\to 0$）时，有 $\lVert Tx_n-Tx_0\rVert_Y\to 0$，即 $Tx_n\xrightarrow{Y}Tx_0$。前者在 $X$ 的范数意义下收敛，后者在 $Y$ 的范数意义下收敛。若 $T$ 在 $X$ 上每一点连续，记 $T\in C(X,Y)$。

### 一点连续与处处连续

**定理 1**：设 $T$ 为 $(X,\lVert\cdot\rVert_X)$ 到 $(Y,\lVert\cdot\rVert_Y)$ 的线性算子，则
$$
T\in C(X,Y)\ \Longleftrightarrow\ T\ \text{在某一点 }x_0\in X\ \text{处连续}.
$$

**证明**：

- 「$\Rightarrow$」：若 $T$ 在 $X$ 上处处连续，则当然在任意给定点 $x_0$ 连续。
- 「$\Leftarrow$」：设 $T$ 在 $x_0$ 连续。任取收敛序列 $s_n\xrightarrow{X}s_0$，由线性性
$$
T(s_n)-T(s_0)=T(s_n-s_0).
$$
$X$ 是线性空间，对加法封闭，故可平移把问题归结到零点：$s_n-s_0\to 0$ 且 $s_n-s_0$ 落在 $X$ 中，加上 $x_0$ 得 $s_n-s_0+x_0\xrightarrow{X}x_0$。由 $T$ 在 $x_0$ 处连续，$\lVert T(s_n-s_0+x_0)-Tx_0\rVert_Y\to 0$；又 $T(s_n-s_0+x_0)-Tx_0=T(s_n-s_0)$（线性且 $T0=0$），故 $\lVert T(s_n-s_0)\rVert_Y\to 0$，即 $T(s_n)\xrightarrow{Y}T(s_0)$。故 $T$ 在任意点连续。

直观上：因 $X,Y$ 都是线性空间（对加法封闭），平移后的点仍落在 $X$ 中，于是 $x_0$ 处的连续性可以「平移」到任意点。$\blacksquare$

### 连续性与有界性等价

**定理 2**：设 $T$ 为 $(X,\lVert\cdot\rVert_X)$ 到 $(Y,\lVert\cdot\rVert_Y)$ 的线性算子，则
$$
T\in C(X,Y)\ \Longleftrightarrow\ T\ \text{为有界算子}.
$$

**证明**：

- 「$\Leftarrow$」（有界 $\Rightarrow$ 连续）：设 $\lVert T\rVert\le M$。对 $x_n\xrightarrow{X}x_0$，由线性性与基本不等式
$$
\lVert Tx_n-Tx_0\rVert_Y=\lVert T(x_n-x_0)\rVert_Y\le \lVert T\rVert\,\lVert x_n-x_0\rVert_X\le M\lVert x_n-x_0\rVert_X\to 0,
$$
故 $Tx_n\xrightarrow{Y}Tx_0$，$T$ 在 $x_0$ 连续；由定理 1，$T$ 处处连续。
- 「$\Rightarrow$」（连续 $\Rightarrow$ 有界，反证法）：设 $T$ 连续但不是有界算子。则对任意 $n\in\mathbb{N}$，都存在 $x_n\in X$ 使得
$$
\lVert Tx_n\rVert_Y\ge n\,\lVert x_n\rVert_X .
$$
（否则，若存在 $N$ 使对所有 $x\ne 0$ 都有 $\lVert Tx\rVert_Y<N\lVert x\rVert_X$，则 $\lVert T\rVert\le N$，$T$ 就有界，矛盾。）[^contproof]

::: fill
由线性性（数乘可提出）作归一化：
$$
\left\lVert T\left(\frac{x_n}{n\lVert x_n\rVert_X}\right)\right\rVert_Y
=\frac{\lVert Tx_n\rVert_Y}{n\lVert x_n\rVert_X}\ge 1.
$$
而
$$
\left\lVert\frac{x_n}{n\lVert x_n\rVert_X}\right\rVert_X=\frac{1}{n}\to 0,
$$
即归一化序列趋于 $0$。由 $T$ 在 $0$ 处连续（线性算子一点连续即处处连续），应有 $T\!\left(\dfrac{x_n}{n\lVert x_n\rVert_X}\right)\to T(0)=0$，即其范数趋于 $0$；但上述范数恒 $\ge 1$，矛盾。故 $T$ 必为有界算子。
:::

综合定理 1 与定理 2，对线性算子有
$$
\text{有界算子}\ \iff\ T\in C(X,Y)\ \iff\ T\ \text{在某一点连续}.
$$
即在赋范空间中，线性算子的「有界」「连续」「一点连续」是同一件事。

> 注：这里的「有界」是**有界算子**的意义（$\lVert T\rVert<+\infty$），而非一般函数值域有界的意义——线性映射若非零算子，其值域不可能有界（由齐次性，$\lVert T(\lambda x)\rVert=|\lambda|\lVert Tx\rVert$ 随 $|\lambda|$ 任意增大）。

## 赋范空间上的 Fréchet 导数

### 定义

设 $X,Y$ 为赋范空间，$E\subset X$ 为**开集**（取开集是为了保证 $x$ 周围的点都是内点，从而对充分小的增量 $h$，$x+h\in E$），$f:E\subset X\to Y$ 是一般映射（**不要求线性**）。

设 $x\in E$。若存在有界线性算子 $A\in L(X;Y)$，使得
$$
f(x+h)-f(x)=Ah+R(x;h),
$$
其中余项 $R(x;h)$ 满足
$$
\frac{\lVert R(x;h)\rVert_Y}{\lVert h\rVert_X}\to 0\qquad (h\to 0),
$$
则称 $f$ 在 $x$ 处 **Fréchet 可微**。此时称 $A$ 为 $f$ 在 $x$ 处的 **Fréchet 导数**（Fréchet 导算子），记为 $Df(x)$ 或 $f'(x)$。

### 记号与含义

- $h$：自变量的增量，是 $X$ 中的元素（不再是实数）。
- $Ah$：**线性主部**，对应一元微积分中「导数 $\times$ 增量」；$A$ 本身是 $X\to Y$ 的有界线性算子，故「导数」不再是一个数，而是一个算子。
- $R(x;h)$：误差项，$\lVert R(x;h)\rVert_Y/\lVert h\rVert_X\to 0$，即 $R(x;h)=o(\lVert h\rVert)$。
- $f(x+h)$、$f(x)$ 均为 $Y$ 中元素，二者可作差是因为 $Y$ 是线性空间。

### 与一元微积分的对照

| 一元情形 | 本课推广 |
|---|---|
| 函数 $f:\mathbb{R}\to\mathbb{R}$ | 映射 $f:E\subset X\to Y$ |
| 导数 $f'(x)\in\mathbb{R}$ | Fréchet 导数 $A\in L(X;Y)$ |
| $f(x+h)-f(x)=f'(x)h+o(h)$ | $f(x+h)-f(x)=Ah+o(\lVert h\rVert)$ |
| 乘法 | 线性算子作用 |

可微的局部结构：在 $x$ 附近，$f$ 的图像被线性算子 $A$ 作用后的直线 $f(x)+Ah$ 相切，误差 $R(x;h)$ 是曲线与切线之间的差距，且满足 $\lVert R(x;h)\rVert/\lVert h\rVert\to 0$（$h\to 0$）。

## 例题：非线性算子的 Fréchet 可微性

回到 $C[a,b]$（取无穷范数 $\lVert\cdot\rVert_\infty$），取 $E$ 为全空间，定义算子
$$
\overline{T}:C[a,b]\to C[a,b],\qquad (\overline{T}x)(t)=\int_a^t x^2(s)\,ds,\qquad x\in C[a,b].
$$
由含平方知 $\overline{T}$ **不是线性算子**，是非线性映射，不能直接使用线性算子的结论，必须回到可微定义逐项检验。

**思路**：按定义检验两件事——① 增量中关于 $h$ 的线性部分是否构成有界线性算子；② 余项除以 $\lVert h\rVert_\infty$ 是否趋于零。

**解答**：

展开增量：
$$
\overline{T}(x+h)-\overline{T}x
=\int_a^t (x(s)+h(s))^2\,ds-\int_a^t x^2(s)\,ds
=\int_a^t 2x(s)h(s)\,ds+\int_a^t h^2(s)\,ds .
$$
其中 $x^2$ 项相减消去。

**第一步（线性主部）**：$x$ 固定时，映射
$$
h\longmapsto \int_a^t 2x(s)h(s)\,ds
$$
关于 $h$ 是线性的。

::: fill
{+它是连续（有界）线性映射：对任意 $\lVert h\rVert_\infty=1$ 与 $a\le t\le b$，有
$$
\left\lvert\int_a^t 2x(s)h(s)\,ds\right\rvert
\le \int_a^t 2|x(s)|\,|h(s)|\,ds
\le 2\int_a^b |x(s)|\,ds,
$$
故 $\left\lVert h\mapsto\int_a^t 2x(s)h(s)\,ds\right\rVert\le 2\int_a^b |x(s)|\,ds$（与 $h$ 无关的常数），因而有界。+}
:::

故线性主部 $Ah$ 即 $\overline{T}'(x)h=\displaystyle\int_a^t 2x(s)h(s)\,ds$。[^selfwork]

**第二步（余项趋于零）**：

::: fill
{+余项 $R(x;h)=\displaystyle\int_a^t h^2(s)\,ds$。考察比值并把 $\lVert h\rVert_\infty$ 提到积分外：
$$
\left\lvert\int_a^t h^2(s)\,ds\right\rvert
\le \int_a^t h^2(s)\,ds
\le \lVert h\rVert_\infty^2\int_a^t ds
\le (b-a)\,\lVert h\rVert_\infty^2,\qquad \forall a\le t\le b.
$$
对 $t\in[a,b]$ 取最大值（上确界范数），得
$$
\left\lVert\displaystyle\int_a^t h^2(s)\,ds\right\rVert_\infty
\le (b-a)\,\lVert h\rVert_\infty^2,
$$
于是
$$
\frac{\left\lVert\displaystyle\int_a^t h^2(s)\,ds\right\rVert_\infty}{\lVert h\rVert_\infty}
\le (b-a)\,\lVert h\rVert_\infty
\xrightarrow{\lVert h\rVert_\infty\to 0} 0.
$$+}
:::

**结论**：主部关于 $h$ 线性且有界，余项是 $o(\lVert h\rVert_\infty)$，故 $\overline{T}$ 在 $x$ 处 Fréchet 可微，其微分为
$$
\overline{T}'(x)h=\int_a^t 2x(s)h(s)\,ds,\qquad h\in C[a,b].
$$
本例说明：非线性映射也可以处处 Fréchet 可微；微分以线性算子的形式作用在增量 $h$ 上。[^selfwork]

---

[^reversetriangle]: 板书增量原文为「若 $\lim x_n=x_0$，则 $\lVert x_n\rVert\to\lVert x_0\rVert$，因为 $\lvert\lVert x_n\rVert-\lVert x_0\rVert\rvert\le\lVert x_n-x_0\rVert$」。转写中「x 趋于 x 零」按范数收敛理解，即 $\lVert x_n-x_0\rVert\to 0$。反方向三角不等式的推导为标准结果，已补入。
[^eucnorm]: 板书增量原文为「例：$\left(\mathbb{R}^n,\ \lVert x\rVert=\sqrt{\sum_{i=1}^n x_i^2}\right)$」，未重复验证三角不等式（老师说「范畴三角我就不抄了，因为大家肯定都知道」），三角不等式作为已知结论直接使用，此处仅标注依据。
[^cbabach]: $(C[a,b],\lVert\cdot\rVert_\infty)$ 是 Banach 空间是标准结果，课上直接引用（「这个上面是 Banach 空间，大家都是知道的」），未展开证明。
[^onespace]: 课上例 3 原意是把同一连续函数空间 $C[a,b]$ 配 $L^1$ 范数 $\lVert f\rVert_1=\int_a^b|f(x)|dx$ 作为一个范数（后续例 2 即在此范数下讨论）；未断言此范数下 $C[a,b]$ 的完备性（完备化才是 $L^1$ 空间）。
[^matrixsize]: 转写与部分板书增量将矩阵阶数写作「$n$ 乘 $m$」，按标准线性代数约定（$T:\mathbb{R}^n\to\mathbb{R}^m$ 对应 $m\times n$ 矩阵，即 $m$ 行 $n$ 列、$Tx=Mx$ 要求 $M$ 有 $m$ 行 $n$ 列）修正为 $m\times n$ 阶。
[^basissketch]: 课堂证明思路：「$\mathbb{R}^n$ 一定可以找到一组基，只要把基底的向量（的像）拿到，就拿到任何一个向量的像；基底向量（的像）实际上就是系数矩阵」。板书未给出完整证明，此处按该思路补全。
[^injective]: 转写与板书增量将第二个定理表述为「$\mathbb{R}^n$ 上的线性映射 $T$ 是单射 $\iff$ 值域为 $\mathbb{R}^n$」。按标准线性代数约定，该等价关系在 $T:\mathbb{R}^n\to\mathbb{R}^n$（方阵）时成立；一般 $T:\mathbb{R}^n\to\mathbb{R}^m$（$n\ne m$）时，单射的充要条件是对应矩阵列满秩（$\operatorname{rank}M=n$，$n\le m$），值域维数为 $n$ 而非整个 $\mathbb{R}^m$（除非 $m=n$）。此处按一般情形表述。
[^rankproof]: 课堂证明为口述简述（「矩阵一定是满秩」「不是满秩就找到 $x_1\ne x_2$ 使 $Tx_1=Tx_2$」「满秩则基映射过去还是基」），此处按线性代数标准结果补全。
[^affine]: 转写中老师原话较含糊（「七 x 等于 x 加 c，c 是不等于 0 的项」），按 $T(x)=x+c$（$c\ne 0$）理解；它是一次（仿射）函数，高中数学中常称「线性」，但按本课线性映射定义（须 $T(0)=0$）不是线性映射。
[^positivity]: 板书讨论「范数等于零等价于零算子」的口述较简短（「如果等于零，那么随便找什么样的非零元素 $x$，经过上面这个分子一定是零」），此处按标准论证补全。
[^triangleoperator]: 板书仅给出结论「$\lVert T_1+T_2\rVert\le\lVert T_1\rVert+\lVert T_2\rVert$」（「当然是了，这叫 $T_1T_2$」），未写出推导，此处按标准放缩补全。
[^reachbound]: 板书例 1 未给出下界（取 $x\equiv 1$）的完整计算，仅口述「取 $x(t)$ 恒等于一」与「supremum 就会大于它」。下界计算（$\lVert Tx\rVert_\infty=b-a$）按算子范数定义补全。
[^boardtotal]: 板书增量在例 2 上方有一行「总上 $\lVert T\rVert=(b-a)$」，与例 2 的推导结果 $\dfrac{(b-a)^2}{2}$ 矛盾；该行为例 1 结论的残留或笔误（「总上」应为「综上」），应以例 2 的推导结果为准。
[^boundedstep]: 板书第 3 步仅写「$\circled 4$ 中取 $\varepsilon=1$，$\lVert T_n-T_0\rVert<1\Rightarrow\lVert T_n\rVert\le 1+\lVert T_0\rVert$」，随后「$\lVert Tx\rVert_Y=\lim\lVert T_nx\rVert_Y\le\cdots$ 有界」；此处按三角不等式与范数连续性补全推导。
[^contproof]: 板书仅给出「$\frac{\lVert Tx_n\rVert_Y}{n\lVert x_n\rVert_X}\ge 1\Rightarrow\left\lVert T\left(\frac{x_n}{n\lVert x_n\rVert_X}\right)\right\rVert_Y\ge 1$」，归一化序列趋于零与矛盾的论证口述较简略，此处补全。
[^selfwork]: 课上老师要求同学「大家自己回去算一算」线性主部的有界性细节与余项估计，此处按定义补全计算。
