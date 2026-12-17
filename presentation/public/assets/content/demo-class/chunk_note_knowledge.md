# 知识

> 未审阅

## 上一章回顾与本章目标

### 连续映射一章的内容回顾

上一章讨论距离空间、赋范空间之间的连续映射，主要内容包括：

- 连续函数（连续映射）的定义：在一般距离空间上给出，形式与 $\mathbb{R}^n$ 上连续函数的定义类似．
- 开集的原像是开集，闭集的原像是闭集．
- 连续映射在完备性、紧性、一致连续性、连通性方面的性质．
- 不动点定理：课上提到三个，详讲的是压缩映射不动点定理——完备距离空间上的压缩自映射必有不动点，且不动点唯一；并配有两个例子，其余两个未展开．
- 随后若干命题的陈述对象是连续映射，而不是一般映射[^review-terms]．
- 赋范空间部分的对应结论．

### 从连续到微分

- 学完连续映射后进入微分学：把数域上可导、可微的性质推广到线性赋范空间[^diff-chapter]．
- 范数可导出度量，故同一结论在赋范空间中的形式强于在度量空间中的形式．
- 微积分学并非所有结论都能推广到一般赋范空间．
- 哪些结论可以推广、推广后成立的是哪种情形，是本章重点关注的内容．

## 赋范线性空间

### 记号约定

$X$ 是线性空间，其上赋范数 $\|\cdot\|$．微分学研究的是映射，涉及两个不同的赋范空间，故在范数符号下加空间下标：$\|\cdot\|_X$、$\|\cdot\|_Y$．若自变量与因变量同属 $X$，则不加下标，记 $\|\cdot\|$．

范数满足三条公理，课上不再重复，此处补入[^norm-axioms]．

::: fill
范数 $\|\cdot\|:X\to\mathbb{R}$ 满足：$\|x\|\ge 0$，且 $\|x\|=0$ 当且仅当 $x=0$；$\|\alpha x\|=|\alpha|\,\|x\|$；$\|x+y\|\le\|x\|+\|y\|$．
:::

### 范数映射的连续性

范数本身是一个映射 $\|\cdot\|:X\to\mathbb{R}_{\ge 0}$．

**命题** 赋范空间上的范数 $\|\cdot\|:X\to\mathbb{R}$ 是连续映射．

**证明** 设 $x_n\to x_0$，即 $\|x_n-x_0\|\to 0$．由反向三角不等式

$$\big|\|x_n\|-\|x_0\|\big|\le\|x_n-x_0\|,$$

得 $\|x_n\|\to\|x_0\|$．故 $\|\cdot\|$ 连续[^norm-continuity]．$\square$

::: fill
上述不等式由 $\|x_n\|\le\|x_0\|+\|x_n-x_0\|$ 与 $\|x_0\|\le\|x_n\|+\|x_n-x_0\|$ 两式相减得到．
:::

### Banach 空间

**定义** 完备的赋范空间称为 Banach 空间（巴拿赫空间）[^banach-name]．

这里的完备性指范数导出的度量意义下的完备性：赋范且完备，才是 Banach 空间．

### 例子

**例 1** 在 $\mathbb{R}^n$ 上令

$$\|x\|=\Big(\sum_{i=1}^{n}x_i^2\Big)^{1/2},$$

这是范数，相应的 $\mathbb{R}^n$ 是 Banach 空间．

**例 2** 在 $C[a,b]$ 上令

$$\|f\|_\infty=\max_{a\le x\le b}|f(x)|,$$

这是范数，记作 $\|\cdot\|_\infty$．在同一空间上令

$$\|f\|_1=\int_a^b|f(x)|\,dx,$$

它也是范数；两式的符号与区间写法见[^norm-examples]．$C[a,b]$ 赋 $\|\cdot\|_\infty$ 后是 Banach 空间[^sup-norm-banach]．

::: fill
三角不等式的验证：$\max_x|f(x)+g(x)|\le\max_x|f(x)|+\max_x|g(x)|$，$\int_a^b|f+g|\le\int_a^b|f|+\int_a^b|g|$；正定性与齐次性由绝对值的相应性质直接得到．
:::

## 线性映射及其矩阵表示

### 线性映射的定义

设 $X$、$Y$ 为线性空间，$T:X\to Y$ 为映射．若对任意 $x_1,x_2\in X$ 与任意数 $\alpha,\beta$ 有

$$T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2,$$

则称 $T$ 为线性映射[^linear-symbols]．此处只引入映射本身，不研究其进一步的性质．

### 线性映射与矩阵的一一对应

**定理** 设 $T:\mathbb{R}^n\to\mathbb{R}^m$ 为线性映射，则 $T$ 与一个 $m\times n$ 矩阵一一对应：存在唯一矩阵 $A$，使 $Tx=Ax$ 对一切 $x\in\mathbb{R}^n$ 成立；反之每个 $m\times n$ 矩阵通过 $x\mapsto Ax$ 给出 $\mathbb{R}^n\to\mathbb{R}^m$ 的线性映射[^matrix-size]．

**证明思路** $\mathbb{R}^n$ 有基 $e_1,\dots,e_n$．确定 $Te_1,\dots,Te_n$ 就确定了 $T$ 在任意点的值；这些像构成 $\mathbb{R}^m$ 中的一组向量，其坐标排成矩阵即为 $A$．

::: fill
对 $x=\sum_{j=1}^n x_j e_j$，由线性得 $Tx=\sum_{j=1}^n x_j\,Te_j$．以 $Te_j$ 为第 $j$ 列排成矩阵 $A=(a_{ij})$，其中 $a_{ij}$ 是 $Te_j$ 的第 $i$ 个坐标，则 $(Ax)_i=\sum_{j=1}^n a_{ij}x_j$，故 $Tx=Ax$．唯一性：若 $Ax=Bx$ 对一切 $x$ 成立，取 $x=e_j$ 得两矩阵第 $j$ 列相同．反向：矩阵乘法满足 $A(\alpha x_1+\beta x_2)=\alpha Ax_1+\beta Ax_2$，故 $x\mapsto Ax$ 线性．
:::

### 方阵情形：单射与满秩

**命题** 设 $T:\mathbb{R}^n\to\mathbb{R}^n$ 为线性映射，$A$ 为其矩阵．则 $T$ 是单射（一对一）当且仅当 $A$ 满秩，即 $\operatorname{rank}A=n$[^square-case]．

**证明**

（1）若 $A$ 不满秩，则齐次方程组 $Ax=0$ 有非零解，取 $0\ne x\in\ker A$．于是 $Tx=0=T0$ 而 $x\ne 0$，$T$ 不是单射．

（2）若 $T$ 是单射，则由 $A0=0$ 知 $Ax=0$ 只有零解，故 $A$ 满秩．

（3）若 $A$ 满秩，则 $Ax=0$ 只有零解．由 $T(x_1-x_2)=A(x_1-x_2)$，$Tx_1=Tx_2$ 蕴含 $A(x_1-x_2)=0$，从而 $x_1=x_2$，$T$ 是单射．

::: fill
在有限维情形由秩定理，$\dim\ker T+\operatorname{rank}A=n$；故 $A$ 满秩也等价于 $T$ 是满射，此时 $T$ 是双射．
:::

课上到此结束，结尾另有「注：若 $T$ 不是……」一处未展开[^transcript-end]．

[^review-terms]: 转写 [420–440 s] 中的「broad 动态」「法权命题」「销导」等术语无法由上下文还原，此处只记录这些内容在上一章中的位置，不对术语作断言．

[^diff-chapter]: 转写 [460 s] 作「线性变换空间当中的维数」，据后文「什么叫可微分」及把数域上的可导性质推广到线性空间的说法，应为「线性赋范空间上的微分学」；同一段 [500 s] 的「重量」是「度量」的识别错误．

[^norm-axioms]: 转写 [580–600 s] 教师以「有三条……这个我就不讲了」跳过范数公理，此处按标准定义补入三条公理．

[^norm-continuity]: 转写 [660–680 s] 作「若 limit 这个 x 趋向于正无大的时候……这个 x 是等于 x 0 的」，据后文「x 减 x0 的范数趋向于 0」应为 $x_n\to x_0$，已按后者改写．

[^banach-name]: 转写 [740–760 s] 作「巴纳赫空间」，即 Banach 空间；课上强调完备性相对范数导出的度量而言．

[^norm-examples]: 转写 [780 s] 作「R2」，而求和指标到 $n$，故取 $\mathbb{R}^n$．转写 [820–840 s] 的「10破坏」「连乘」是 $\max$ 的识别错误，「这块是 1」指下标 $1$，$a$ 到 $b$ 上的那一项为 $\int_a^b|f(x)|\,dx$．

[^sup-norm-banach]: 转写 [860 s] 的完备性判断针对 $\|\cdot\|_\infty$．$C[a,b]$ 赋 $\|\cdot\|_1$ 不完备：以连续函数逼近阶梯函数，可得 $\|\cdot\|_1$ 下的 Cauchy 列，其极限不属于 $C[a,b]$．

[^linear-symbols]: 转写 [940–960 s] 把系数误识为「t r」与「beta」，按线性映射的标准形式写为 $T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2$．

[^matrix-size]: 转写 [1020 s] 作「n 乘 m 阶矩阵」；因 $x\in\mathbb{R}^n$、$Tx\in\mathbb{R}^m$，乘法相容要求 $A$ 为 $m\times n$，故以前者为准．

[^square-case]: 转写 [1180–1240 s] 中命题陈述受损（「弦月色」「切子域」等），据随后证明（满秩、$x_1-x_2$ 落在零空间、$Ax=0$ 只有零解）还原为单射与满秩的等价．

[^transcript-end]: 转写止于 [1320 s]「那么注，若，若 T 不是，」，随后内容缺失，此处不作补写．

# 赋范空间与线性映射

## 赋范空间与范数

### 定义与记号

设 $X$ 为线性空间．$X$ 上的范数 $\|\cdot\|_X$ 是 $X\to\mathbb{R}$ 的映射，满足以下三条[^norm-axioms]：

::: fill
（1） $\|x\|\ge 0$；$\|x\|=0$ 当且仅当 $x=0$．

（2） $\|\alpha x\|=|\alpha|\,\|x\|$．

（3） $\|x+y\|\le\|x\|+\|y\|$．
:::

范数取值非负，因此范数本身就是一个映射，其定义域是 $X$．

线性空间 $X$ 与其上的范数 $\|\cdot\|_X$ 合称赋范空间．范数用下标标明所在空间：$\|\cdot\|_X$ 是 $X$ 上的范数，$\|\cdot\|_Y$ 是 $Y$ 上的范数．

### 范数的连续性

**命题** 设 $x_n,x_0\in X$ 且 $x_n\to x_0$，即 $\|x_n-x_0\|\to 0$，则 $\|x_n\|\to\|x_0\|$．因此范数 $\|\cdot\|:X\to\mathbb{R}$ 是连续映射．

**证明** 对任意 $x,y\in X$，反向三角不等式给出

$$\bigl|\|x\|-\|y\|\bigr|\le\|x-y\|.$$

取 $x=x_n$、$y=x_0$，得

$$\bigl|\|x_n\|-\|x_0\|\bigr|\le\|x_n-x_0\|.$$

由 $x_n\to x_0$ 知右端趋于 $0$，故 $\bigl|\|x_n\|-\|x_0\|\bigr|\to 0$，即 $\|x_n\|\to\|x_0\|$．所以范数是连续映射[^norm-continuity]．

## 巴拿赫空间

### 定义

完备的赋范空间称为巴拿赫空间[^banach-name]．完备性相对于范数导出的度量而言：以 $\|x-y\|$ 作为 $x$ 与 $y$ 的距离，每个 {+Cauchy 列（即满足 $\|x_n-x_m\|\to 0$，当 $n,m\to\infty$ 的列）+} 都收敛于 $X$ 中的点．

### 赋范空间的例子

**例 1** 取 $X=\mathbb{R}^n$ 与欧氏范数

$$\|x\|=\sqrt{\sum_{i=1}^{n}x_i^2},\qquad x=(x_1,\dots,x_n)\in\mathbb{R}^n.$$

课上指出按定义逐条验算即可，验算从略．

**例 2** 取 $X=C[a,b]$，即 $[a,b]$ 上连续函数全体，取

$$\|f\|_\infty=\max_{a\le x\le b}|f(x)|.$$

$\|\cdot\|_\infty$ 是 $C[a,b]$ 上的范数；在此范数下 $C[a,b]$ 完备，故为巴拿赫空间[^cab-notation]．以后这类范数统一记作 $\|\cdot\|_\infty$．

**例 3** 同一个线性空间 $C[a,b]$ 上还可以取

$$\|f\|_1=\int_a^b|f(x)|\,\mathrm{d}x,$$

它也是 $C[a,b]$ 上的范数．例 2 与例 3 说明同一线性空间可以赋不同的范数．

::: fill
例 2 中三角不等式的验证归结为

$$\max_{a\le x\le b}\bigl|f(x)+g(x)\bigr|\le\max_{a\le x\le b}|f(x)|+\max_{a\le x\le b}|g(x)|$$

例 3 中归结为

$$\int_a^b\bigl|f(x)+g(x)\bigr|\,\mathrm{d}x\le\int_a^b|f(x)|\,\mathrm{d}x+\int_a^b|g(x)|\,\mathrm{d}x$$

其余两条公理逐点成立；$\|f\|_1=0$ 推出 $f\equiv 0$ 用到 $f$ 连续，这由 $C[a,b]$ 保证．
:::

## 线性映射

### 定义

设 $X,Y$ 为数域 $\mathbb{K}$ 上的线性空间，$T:X\to Y$．若对任意 $\alpha,\beta\in\mathbb{K}$ 与任意 $x_1,x_2\in X$ 都有

$$T(\alpha x_1+\beta x_2)=\alpha T(x_1)+\beta T(x_2),$$

则称 $T$ 为线性映射．此处数域 $\mathbb{K}$ 可以是复数域，故 $\alpha,\beta$ 不必为实数．

该等式包含两条要求．取 $\alpha=\beta=1$ 得可加性 $T(x_1+x_2)=T(x_1)+T(x_2)$，由可加性又得 $T(0)=0$；再取 $\beta=0$ 得齐性 $T(\alpha x_1)=\alpha T(x_1)$．

### 线性映射的矩阵表示

**定理** 设 $T:\mathbb{R}^n\to\mathbb{R}^m$ 为线性映射，则 $T$ 与一个 $m\times n$ 阶矩阵一一对应[^matrix-dimension]：存在唯一的 $M$ 使

$$Tx=Mx,\qquad x\in\mathbb{R}^n.$$

反过来，每个 $M\in\mathbb{R}^{m\times n}$ 通过 $x\mapsto Mx$ 给出 $\mathbb{R}^n\to\mathbb{R}^m$ 的线性映射．

**思路** 线性映射由基向量的像决定．取 $\mathbb{R}^n$ 的一组基，算出每个基向量的像，把这些像一个一个排成列，即得矩阵；任意 $x$ 写成基的线性组合后，用线性性展开就得到 $Tx=Mx$．

**证明**

::: fill
取 $\mathbb{R}^n$ 的标准基 $e_1,\dots,e_n$，记 $a_i=Te_i\in\mathbb{R}^m$，令 $M=(a_1\ a_2\ \cdots\ a_n)$，即 $M$ 的第 $i$ 列为 $a_i$．任意 $x\in\mathbb{R}^n$ 写成 $x=\sum_{i=1}^{n}x_i e_i$，由线性性

$$Tx=\sum_{i=1}^{n}x_i\,Te_i=\sum_{i=1}^{n}x_i a_i=Mx.$$

唯一性：若 $Mx=Nx$ 对一切 $x\in\mathbb{R}^n$ 成立，取 $x=e_i$ 得 $Me_i=Ne_i$，即两矩阵第 $i$ 列相同，故 $M=N$．
:::

反过来，给定矩阵 $M$，映射 $x\mapsto Mx$ 就是矩阵乘法，它满足可加性与齐性，因此是线性映射．课上只给出以基向量像构造矩阵的思路，未写出完整证明；{+基向量的像落在 $\mathbb{R}^m$ 中，按列排列后，线性映射的求值即化为矩阵乘法，这就是对应关系的来源．+}

课上接着给出 $\mathbb{R}^n$ 上线性映射的一个命题，其陈述未完整给出[^segment-cut]．

[^norm-axioms]: 板书在 00:10:00（600 s）至 00:15:00（900 s）之间只写出范数条件编号 ①②③，内容缺失；三条公理按标准定义补入．

[^norm-continuity]: 转写把 $x_n\to x_0$ 记为「limit 这个 x 趋向于正无大」，把 $\bigl|\|x_n\|-\|x_0\|\bigr|$ 记为「x 范数减去 x 范数」（00:11:00--00:12:00，660 s--720 s）；按反向三角不等式补全．

[^banach-name]: 转写中的「巴纳赫」「巴拿赫」为 Banach 的音译，正文统一写巴拿赫空间．

[^cab-notation]: 转写中「c a b」为 $C[a,b]$，「10 破坏」「连乘」为 $\max$ 的识别错误，「这块是 1」指范数下标 $1$（00:13:40--00:14:40，820 s--880 s）．

[^matrix-dimension]: 课上称 $T$ 与「$n$ 乘 $m$ 阶矩阵」一一对应（00:17:00，1020 s）；由 $Tx\in\mathbb{R}^m$ 与 $x\in\mathbb{R}^n$ 知矩阵应为 $m\times n$ 阶，正文按此订正．

[^segment-cut]: 录音在 00:19:40（1180 s）处开始给出 $\mathbb{R}^n$ 上线性映射的命题，转写在该句开头截断，其内容不属于本段范围．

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

## 线性算子范数的计算

本节计算赋范空间上线性算子的范数．例子固定为区间 $[a,b]$ 上的变上限积分算子，先对任意元素估计比值得到上界，再取一个具体元素得到下界，两个界相等即得范数．[^boardgap]

### 变上限积分算子在一致范数下的范数

**问题**．设 $a<b$，取 $X=Y=C[a,b]$，两者都赋一致范数 $\|x\|_\infty=\max\limits_{a\le t\le b}|x(t)|$，算子 $T$ 定义为

$$
(Tx)(t)=\int_a^t x(s)\,ds,\qquad a\le t\le b
$$

求 $\|T\|$．

$T$ 是线性映射．对任意 $\alpha,\beta\in\mathbb{R}$ 与 $x_1,x_2\in C[a,b]$，[^linearity]

$$
T(\alpha x_1+\beta x_2)(t)=\int_a^t\left(\alpha x_1(s)+\beta x_2(s)\right)ds=\alpha\int_a^t x_1(s)\,ds+\beta\int_a^t x_2(s)\,ds=\left(\alpha Tx_1+\beta Tx_2\right)(t)
$$

故 $T$ 为线性映射．按定义，$T$ 的范数为

$$
\|T\|=\sup_{\substack{x\in C[a,b]\\ \|x\|_\infty\neq 0}}\frac{\|Tx\|_\infty}{\|x\|_\infty}
$$

**第一步：上界**．对任意 $x\neq 0$，把绝对值移入积分号并提取公共因子 $\|x\|_\infty$：

$$
\frac{\|Tx\|_\infty}{\|x\|_\infty}=\frac{\max\limits_{a\le t\le b}\left|\int_a^t x(s)\,ds\right|}{\max\limits_{a\le t\le b}|x(t)|}\le\frac{\max\limits_{a\le t\le b}\int_a^t|x(s)|\,ds}{\|x\|_\infty}\le\frac{\|x\|_\infty\cdot\max\limits_{a\le t\le b}(t-a)}{\|x\|_\infty}=b-a
$$

其中用到 $\int_a^t ds=t-a\le b-a$．放大后 $x$ 被约去，右端 $b-a$ 与 $x$ 无关，对一切 $x\neq0$ 成立．对这样的比值取上确界仍有 $\|T\|\le b-a$．(1)

**第二步：下界**．取 $x(t)\equiv 1$，则 $\|x\|_\infty=1$，且 $(Tx)(t)=t-a$，故 $\|Tx\|_\infty=\max\limits_{a\le t\le b}(t-a)=b-a$．比值为 $b-a$；上确界不小于任一比值，故 $\|T\|\ge b-a$．

**结论**．由 (1) 与下界得 $\|T\|=b-a$．由于 $\|T\|<\infty$，$T$ 是有界线性算子．

### 值域改赋 $L^1$ 型范数后的算子范数

积分算子本身不变，只把值域范数换成 $\|y\|_1=\int_a^b|y(t)|\,dt$，即

$$
T:\left(C[a,b],\|\cdot\|_\infty\right)\to\left(C[a,b],\|\cdot\|_1\right),\qquad (Tx)(t)=\int_a^t x(s)\,ds
$$

算子范数的定义同时用到定义域与值域的范数，值域范数改变，算子范数随之改变[^targetnorm]．求法仍是两步．

**第一步：上界**．对任意 $x\neq0$，先把绝对值移入积分号，再用 $\int_a^t ds=t-a\le b-a$ 放大：

$$
\|Tx\|_1=\int_a^b\left|\int_a^t x(s)\,ds\right|dt\le\int_a^b\int_a^t|x(s)|\,ds\,dt\le\|x\|_\infty\int_a^b(t-a)\,dt=\frac{(b-a)^2}{2}\|x\|_\infty
$$

右端与 $x$ 无关，故 $\|T\|\le\dfrac{(b-a)^2}{2}$．

**第二步：下界与结论**．[^sharpfill]

::: fill
取 $x(t)\equiv 1$，则 $\|x\|_\infty=1$，且

$$
\|Tx\|_1=\int_a^b\left|\int_a^t 1\,ds\right|dt=\int_a^b(t-a)\,dt=\frac{(b-a)^2}{2}
$$

故 $\dfrac{\|Tx\|_1}{\|x\|_\infty}=\dfrac{(b-a)^2}{2}$，于是 $\|T\|\ge\dfrac{(b-a)^2}{2}$．综上

$$
\|T\|=\frac{(b-a)^2}{2}
$$

可见同一积分算子仅把值域范数由 $\|\cdot\|_\infty$ 换成 $\|\cdot\|_1$，算子范数即由 $b-a$ 变为 $\dfrac{(b-a)^2}{2}$．
:::

### 求算子范数的两步法

算子范数是上确界，精确值不易直接读出，故分两步计算：

1. 上界：对任意 $x\neq0$ 证明 $\dfrac{\|Tx\|_Y}{\|x\|_X}\le M$，由于 $x$ 任意，得 $\|T\|\le M$；
2. 下界：取一个具体的 $x_0$，使对应比值满足 $\dfrac{\|Tx_0\|_Y}{\|x_0\|_X}\ge M$，由上确界的定义得 $\|T\|\ge M$．

两步合起来给出 $\|T\|=M$．第一步的放大必须与 $x$ 无关，否则不能对 $x$ 取上确界．

[^boardgap]: 板书缺口的起止时间为 1800.000s–1820.000s，该时段未取得板书（识别尝试 3 次失败）．该时段的口头内容为开始计算 $\|Tx\|$ 与 $\|x\|$ 的比值．

[^linearity]: 线性性的验证见 2100.000s 的板书增量，其中取 $\alpha,\beta\in\mathbb{R}$，$x_1(t),x_2(t)\in C[a,b]$．

[^targetnorm]: 值域范数的确认：「1 的范畴」指 $\|\cdot\|_1=\int_a^b|y(t)|\,dt$，定义域的「无穷」指 $\|\cdot\|_\infty$．转写中「英国来」是「映过来」的误识，指 $T$ 把 $x$ 映成的像．

[^sharpfill]: 核心录音在 2380.000s 收尾于上界 $\|T\|\le\frac{(b-a)^2}{2}$．取 $x\equiv1$ 的下界一步按第一例同一方法补全，并据此写出结论．

## 线性算子与算子范数

### 线性算子、有界线性算子与算子范数

设 $(X,\|\cdot\|_X)$ 与 $(Y,\|\cdot\|_Y)$ 为赋范空间．映射 $T:X\to Y$ 若对任意 $\alpha,\beta\in\mathbb{R}$ 及 $x_1,x_2\in X$ 满足

$$T(\alpha x_1+\beta x_2)=\alpha Tx_1+\beta Tx_2$$

则称 $T$ 为线性算子（亦称线性映射）．$T$ 的范数定义为

$$\|T\|=\sup_{x\in X,\ x\neq 0}\frac{\|Tx\|_Y}{\|x\|_X}$$

若存在 $M>0$ 使 $\|T\|\le M$，则称 $T$ 为有界线性算子[^bounded_operator_definition]．

### 算子范数的基本不等式

设 $T:X\to Y$ 为有界线性算子．对任意 $x\in X$，

$$\|Tx\|_Y\le\|T\|\,\|x\|_X$$

证明：当 $x\neq0$ 时，比值 $\|Tx\|_Y/\|x\|_X$ 不超过其上确界 $\|T\|$，两边乘 $\|x\|_X$ 即得．当 $x=0$ 时，两边均为 $0$．[^operator_norm_inequality]

### 例：积分算子在值域取 $\|\cdot\|_1$ 时的范数

**题目** 设 $X=Y=C[a,b]$．$X$ 上取 $\|\cdot\|_\infty$，$Y$ 上取 $\|\cdot\|_1$，线性算子 $T$ 为

$$(Tx)(t)=\int_a^t x(s)\,ds,\qquad a\le t\le b$$

求 $\|T\|$．$X,Y$ 同取 $\|\cdot\|_\infty$ 时已得 $\|T\|=b-a$；现更换 $Y$ 的范数[^example_setup]．

**思路** 分两步．第一步对任意 $x$ 估计比值，得 $\|T\|$ 的上界；第二步取具体的 $x$ 使比值达到该上界，得下界．范数由上确界定义，其上确界未必被某个 $x$ 取到，故两端须分别论证．

**解答** 第一步，上界．对 $x\neq0$，

$$\|T\|=\sup_{x\neq0}\frac{\int_a^b\left|\int_a^t x(s)\,ds\right|dt}{\max_{a\le t\le b}|x(t)|}$$

$$\le\sup_{x\neq0}\frac{\max_{a\le t\le b}|x(t)|\int_a^b\left(\int_a^t ds\right)dt}{\max_{a\le t\le b}|x(t)|}$$

$$=\int_a^b(t-a)\,dt=\frac{1}{2}(b-a)^2$$

第一个不等号用了 $\left|\int_a^t x(s)\,ds\right|\le\int_a^t|x(s)|\,ds\le\max_{a\le t\le b}|x(t)|\int_a^t ds$．于是

$$\|T\|\le\frac{1}{2}(b-a)^2$$

第二步，下界．取 $x(t)\equiv 1$，则 $\|x\|_\infty=1$，且 $(Tx)(t)=t-a\ge0$，于是

$$\frac{\|Tx\|_1}{\|x\|_\infty}=\int_a^b(t-a)\,dt=\frac{1}{2}(b-a)^2$$

故 $\|T\|\ge\frac{1}{2}(b-a)^2$[^test_function_choice]．综上，

$$\|T\|=\frac{1}{2}(b-a)^2$$

**方法** 求算子范数分两步：先证 $\|T\|\le C$，再取特殊的 $x$ 证 $\|T\|\ge C$．更换定义域或值域的范数（如 $\|\cdot\|_1$、$\|\cdot\|_\infty$）会改变范数值，上界也不一定如此整齐．

### 线性算子空间 $L(X,Y)$

$L(X,Y)$ 表示从赋范空间 $X$ 到赋范空间 $Y$ 的全体线性算子的集合[^operator_space_notation]．{+若无界算子也计入，$\|T\|$ 可能取 $+\infty$，不满足范数取有限值的要求；以下验证范数公理时，按有界线性算子全体理解 $L(X,Y)$．+}[^boundedness_assumption]

对 $S,T\in L(X,Y)$ 及 $\lambda\in\mathbb{R}$，按点定义

$$(S+T)x=Sx+Tx,\qquad(\lambda T)x=\lambda(Tx),\qquad x\in X$$

零算子属于 $L(X,Y)$，$-T$ 也属于 $L(X,Y)$．按线性空间的定义逐条验证：加法封闭、零元、负元、数乘封闭、结合律、交换律、分配律[^linear_space_axioms]．因此 $L(X,Y)$ 是线性空间．

$L(X,Y)$ 的元素是映射．以上文定义的算子范数 $\|T\|$ 作为 $L(X,Y)$ 上的范数，需验证范数公理．

（1）非负性：$\|T\|\ge0$．

（2）正定性：若 $\|T\|=0$，则对任意 $x\neq0$ 有 $\|Tx\|_Y=0$，即 $Tx=0$；又 $T0=0$，故 $T$ 为零算子．反之，零算子的范数为 $0$．

（3）齐次性：对 $\lambda\in\mathbb{R}$，

$$\|\lambda T\|=\sup_{x\neq0}\frac{\|\lambda Tx\|_Y}{\|x\|_X}=|\lambda|\sup_{x\neq0}\frac{\|Tx\|_Y}{\|x\|_X}=|\lambda|\,\|T\|$$

其中 $\|\lambda Tx\|_Y=|\lambda|\,\|Tx\|_Y$ 用了 $Y$ 中范数的齐次性．

::: fill
（4）三角不等式：对 $T_1,T_2\in L(X,Y)$ 及 $x\in X$，

$$\|(T_1+T_2)x\|_Y\le\|T_1x\|_Y+\|T_2x\|_Y\le(\|T_1\|+\|T_2\|)\|x\|_X$$

两边除以 $\|x\|_X$ 并对 $x\neq0$ 取上确界，得 $\|T_1+T_2\|\le\|T_1\|+\|T_2\|$[^triangle_inequality_completion]．
:::

综上，$(L(X,Y),\|\cdot\|)$ 为赋范空间．

### 引入线性算子的原因：微分是线性主部

在 $\mathbb{R}^n$ 与 $\mathbb{R}$ 上，$f$ 在 $x$ 处可微，指增量可写成

$$f(x+h)-f(x)=Ah+r(h)$$

其中 $A$ 为线性算子，余项满足 $\|r(h)\|/\|h\|\to0$（$h\to0$）[^differentiability_terms]．线性主部 $A$ 就是微分．在 $\mathbb{R}^n$ 上，$A$ 由偏导数矩阵给出，故线性算子与矩阵一一对应．把 $A$ 视为 $X\to Y$ 的线性算子，即可把微分推广到赋范空间之间的映射．这是先讨论线性算子与算子范数的原因．

[^bounded_operator_definition]: 板书写作「若 $\exists M>0$ 使 $\|T\|\le M$，则称 $T$ 为有界线性算子」．由于 $\|T\|$ 为上确界，可能取 $+\infty$，该条件即 $\|T\|<+\infty$．结合基本不等式，它等价于：存在 $M>0$，使 $\|Tx\|_Y\le M\|x\|_X$ 对一切 $x\in X$ 成立．

[^operator_norm_inequality]: [2740s] 口述原句「那么这个 $Tx$ 变 $y$ 一定是小于等于 $4t$」识别残缺；按同句「算子范数是选 sup，任何一个肯定小于这个算子范数」确定为 $\|Tx\|_Y\le\|T\|\,\|x\|_X$．

[^example_setup]: [2400s] 板书首行「求 $\|T\|=(b-a)$」属前一例，即 $X,Y$ 均取 $\|\cdot\|_\infty$ 时 $\|T\|=b-a$；此处在同一算子上改取 $Y$ 的范数为 $\|\cdot\|_1$．同处口述「小于等于 $2$ 根号 $b$ 减 $a$」与板书不符，按板书与计算取 $\frac{1}{2}(b-a)^2$．

[^test_function_choice]: [2420s–2460s] 口述「取 $x(t)$ 等于什么……等于 $1$ 嘛」「这个 $t$ 出去了」指取 $x(t)\equiv 1$ 时 $\int_a^t ds=t-a$，故 $\|\cdot\|_1$ 中的绝对值可去掉．此时 $\|x\|_\infty=1$，比值即 $\|Tx\|_1$．

[^operator_space_notation]: [2820s–2840s] 讲授以 $L$ 取自 linear operator，记线性算子全体的集合为 $L(X,Y)$；同一处把线性算子称为「线性变换」．

[^boundedness_assumption]: 讲授把 $L(X,Y)$ 定义为全体线性算子；范数公理要求取有限值，而无界算子的 $\|T\|$ 为 $+\infty$，故称 $L(X,Y)$ 为赋范空间时按有界线性算子全体理解．

[^linear_space_axioms]: [2860s–2880s] 口述「集合律」为「结合律」的识别更正；所列公理含加法封闭、零元、负元、数乘封闭、结合律、交换律与分配律．

[^triangle_inequality_completion]: 三角不等式按算子范数定义补出：先在 $Y$ 中用三角不等式，再用基本不等式，最后对 $\|(T_1+T_2)x\|_Y$ 的估计取上确界．

[^differentiability_terms]: [2600s–2700s] 口述中「复变函数」「复杂空间」应为「向量值映射」「赋范空间」；「幼象线」一句无法还原，按上下文取「线性主部即微分」．

## 算子范数与有界线性算子

### 算子范数的定义

设 $(X,\|\cdot\|_X)$ 与 $(Y,\|\cdot\|_Y)$ 为赋范空间，$T:X\to Y$ 为线性算子．$T$ 的范数定义为

$$
\|T\|=\sup_{\substack{x\ne0\\ x\in X}}\frac{\|Tx\|_Y}{\|x\|_X}
$$

定义中的限制 $x\ne0$ 来自比式 $\|Tx\|_Y/\|x\|_X$ 的分母．

### 基本估计

**命题** 对一切 $x\in X$ 有

$$
\|Tx\|_Y\le\|T\|\,\|x\|_X
$$

**证明** 当 $x\ne0$ 时，$\dfrac{\|Tx\|_Y}{\|x\|_X}$ 属于取上确界的集合，故不超过上确界 $\|T\|$；两边乘以 $\|x\|_X>0$ 即得．当 $x=0$ 时，由线性性 $T0=0$，两端同为 $0$．$\square$

{+由定义，$\|T\|$ 是使 $\|Tx\|_Y\le M\|x\|_X$ 对一切 $x$ 成立的最小非负常数 $M$．+}

### 有界线性算子

**定义** 若存在 $M>0$ 使得 $\|T\|\le M$，则称线性算子 $T$ 为有界线性算子．

定义也写成：存在 $M>0$，使对一切 $x\in X$ 有 $\|Tx\|_Y\le M\|x\|_X$[^bounded-forms]．两种写法等价：由 $\|T\|\le M$ 与基本估计得后一不等式；由后一不等式对 $x\ne0$ 取上确界得 $\|T\|\le M$．

$\|T\|=+\infty$ 时不存在这样的 $M$，$T$ 无界．

## 线性算子空间 $L(X,Y)$

### 定义

记

$$
L(X,Y)=\{T:X\to Y\mid T\text{ 为线性映射}\},
$$

即 $X$ 到 $Y$ 的全部线性映射的全体[^LXY-notation]．

在 $L(X,Y)$ 上按点定义加法与数乘：对 $x\in X$，

$$
(T_1+T_2)x=T_1x+T_2x,\qquad (\lambda T)x=\lambda Tx
$$

### $L(X,Y)$ 是线性空间

**命题** $L(X,Y)$ 按上述运算构成线性空间．

**证明** 需验证加法与数乘的封闭性，以及零元、负元的存在；结合律、交换律、分配律由 $Y$ 中相应公理逐点得到[^LXY-structure]．

::: fill
（1）加法封闭：设 $T_1,T_2\in L(X,Y)$，则对任意数 $\alpha,\beta$ 与 $x_1,x_2\in X$，

$$
(T_1+T_2)(\alpha x_1+\beta x_2)=T_1(\alpha x_1+\beta x_2)+T_2(\alpha x_1+\beta x_2)=\alpha(T_1+T_2)x_1+\beta(T_1+T_2)x_2
$$

故 $T_1+T_2\in L(X,Y)$．

（2）数乘封闭：设 $T\in L(X,Y)$，$\lambda$ 为数，则

$$
(\lambda T)(\alpha x_1+\beta x_2)=\lambda\bigl(\alpha Tx_1+\beta Tx_2\bigr)=\alpha(\lambda T)x_1+\beta(\lambda T)x_2
$$

故 $\lambda T\in L(X,Y)$．

（3）零元为零算子 $\Theta x=0$，负元为 $(-T)x=-Tx$．两者都是线性映射，且 $T+\Theta=T$，$T+(-T)=\Theta$．
:::

### 算子范数使 $L(X,Y)$ 成为赋范空间

**命题** 由 $\|T\|=\sup\limits_{x\ne0}\dfrac{\|Tx\|_Y}{\|x\|_X}$ 定义的 $\|T\|$ 是 $L(X,Y)$ 上的范数，故 $(L(X,Y),\|\cdot\|)$ 为赋范空间．

**证明** 三条范数公理逐条验证[^LXY-norm]．

::: fill
（1）非负与正定：$\|T\|$ 是一些非负数之比的上确界，故 $\|T\|\ge0$．若 $\|T\|=0$，则对每个 $x\ne0$ 都有 $\dfrac{\|Tx\|_Y}{\|x\|_X}=0$，即 $Tx=0$；又 $T0=0$，故 $T$ 为零算子．反之零算子的范数为 $0$．

（2）齐性：对任意数 $\lambda$ 与 $x\ne0$，

$$
\frac{\|(\lambda T)x\|_Y}{\|x\|_X}=\frac{\|\lambda Tx\|_Y}{\|x\|_X}=|\lambda|\,\frac{\|Tx\|_Y}{\|x\|_X}
$$

对 $x\ne0$ 取上确界得 $\|\lambda T\|=|\lambda|\,\|T\|$．

（3）三角不等式：对任意 $x\ne0$，

$$
\frac{\|(T_1+T_2)x\|_Y}{\|x\|_X}\le\frac{\|T_1x\|_Y+\|T_2x\|_Y}{\|x\|_X}\le\|T_1\|+\|T_2\|
$$

右端与 $x$ 无关，对 $x\ne0$ 取上确界得 $\|T_1+T_2\|\le\|T_1\|+\|T_2\|$．
:::

## 例题：变上限积分算子的范数

### 题目

设 $a<b$，$x\in C[a,b]$，定义

$$
(Tx)(t)=\int_a^t x(s)\,ds,\qquad a\le t\le b
$$

变上限积分连续，故 $Tx\in C[a,b]$．$T$ 是线性映射[^linearity-skip]：对任意数 $\alpha,\beta$ 与 $x_1,x_2\in C[a,b]$，

$$
T(\alpha x_1+\beta x_2)(t)=\int_a^t\bigl(\alpha x_1(s)+\beta x_2(s)\bigr)ds=\alpha(Tx_1)(t)+\beta(Tx_2)(t)
$$

三个小题分别取 $C[a,b]$ 上不同的范数组合，计算 $\|T\|$[^three-cases]．

### 思路

算子范数是上确界，不易直接读出，故分两步计算[^two-step]：

1. 上界：对任意 $x\ne0$ 证明 $\dfrac{\|Tx\|_Y}{\|x\|_X}\le M$，右端与 $x$ 无关，故 $\|T\|\le M$；
2. 下界：取一个具体的 $x_0$，使 $\dfrac{\|Tx_0\|_Y}{\|x_0\|_X}\ge M$，由上确界的定义得 $\|T\|\ge M$．

两步合起来给出 $\|T\|=M$．第一步的放缩必须与 $x$ 无关，否则不能对 $x$ 取上确界．

### 解答一：$X=Y=(C[a,b],\|\cdot\|_\infty)$

**上界**．对任意 $x\ne0$，把绝对值移入积分号，再用 $\int_a^t ds=t-a\le b-a$ 放大：

$$
\frac{\|Tx\|_\infty}{\|x\|_\infty}=\frac{\max\limits_{a\le t\le b}\left|\int_a^t x(s)\,ds\right|}{\max\limits_{a\le t\le b}|x(t)|}\le\frac{\max\limits_{a\le t\le b}\int_a^t|x(s)|\,ds}{\|x\|_\infty}\le\frac{\|x\|_\infty\max\limits_{a\le t\le b}(t-a)}{\|x\|_\infty}=b-a
$$

故 $\|T\|\le b-a$．

**下界**．取 $x_0(t)\equiv1$，则 $\|x_0\|_\infty=1$，$(Tx_0)(t)=t-a$，$\|Tx_0\|_\infty=b-a$，比值为 $b-a$，故 $\|T\|\ge b-a$．

**结论**．$\|T\|=b-a$．该值有限，$T$ 是有界线性算子．

### 解答二：$X=(C[a,b],\|\cdot\|_1)$，$Y=(C[a,b],\|\cdot\|_\infty)$

**上界**．对任意 $x\ne0$，由 $\left|\int_a^t x(s)\,ds\right|\le\int_a^b|x(s)|\,ds$ 得

$$
\frac{\|Tx\|_\infty}{\|x\|_1}=\frac{\max\limits_{a\le t\le b}\left|\int_a^t x(s)\,ds\right|}{\int_a^b|x(s)|\,ds}\le\frac{\int_a^b|x(s)|\,ds}{\int_a^b|x(s)|\,ds}=1
$$

故 $\|T\|\le1$．

**下界**．取 $x_0(t)\equiv1$，则 $\|x_0\|_1=\int_a^b 1\,ds=b-a$，$\|Tx_0\|_\infty=b-a$，比值为 $1$，故 $\|T\|\ge1$．

**结论**．$\|T\|=1$．

### 解答三：$X=(C[a,b],\|\cdot\|_\infty)$，$Y=(C[a,b],\|\cdot\|_1)$

**上界**．对任意 $x\ne0$，把绝对值移入积分号，并估计内层积分：

$$
\|Tx\|_1=\int_a^b\left|\int_a^t x(s)\,ds\right|dt\le\int_a^b\int_a^t|x(s)|\,ds\,dt\le\|x\|_\infty\int_a^b(t-a)\,dt=\frac{(b-a)^2}{2}\|x\|_\infty
$$

故 $\|T\|\le\dfrac{(b-a)^2}{2}$．

**下界**．取 $x_0(t)\equiv1$，则 $\|x_0\|_\infty=1$，且

$$
\|Tx_0\|_1=\int_a^b(t-a)\,dt=\frac{(b-a)^2}{2}
$$

比值为 $\dfrac{(b-a)^2}{2}$，故 $\|T\|\ge\dfrac{(b-a)^2}{2}$．

**结论**．$\|T\|=\dfrac{(b-a)^2}{2}$．

### 三个结果的比较

算子 $T$ 未改变，只改变定义域或值域的范数，算子范数依次为 $b-a$、$1$、$\dfrac{(b-a)^2}{2}$[^board-rewrite]．算子范数同时依赖两个空间的范数：值域范数改变时，同样的像 $\|Tx\|$ 换了度量方式；定义域范数改变时，分母 $\|x\|_X$ 改变．三个值都有限，$T$ 在三种范数组合下都是有界线性算子．

## 脚注

[^bounded-forms]: 有界性的两种写法分别见于 3000 s 的板书「若 $\exists M>0$ s.t. $\|T\|\le M$」与 3300 s 的板书「若 $\exists M>0$ s.t. $\|Tx\|\le M\|x\|$」，正文并列并给出等价推导．

[^LXY-notation]: 板书作 $L(X,Y)=\{X\text{ 到 }Y\text{ 的所有线性映射的全体}\}$，$L$ 取自 linear operator，正文统一写 $L(X,Y)$．

[^LXY-structure]: 板书只写「验证 $L(X,Y)$ 亦为线性空间」，口头列举了加法封闭、零元、负元、数乘封闭以及结合律、交换律、分配律；逐条验算据此补入．

[^LXY-norm]: 板书只写「$(L(X,Y),\|\cdot\|)$ 亦赋范空间」；口头说明了非负性、$\|T\|=0$ 推出 $T$ 为零算子、数乘齐性与三角不等式，验算据此补入．

[^three-cases]: 三种范数组合取自 3300 s 的板书．第二例在 2540 s 有口头提示：把定义域范数换成 $\|\cdot\|_1$，值域范数换成 $\|\cdot\|_\infty$．

[^two-step]: 2520 s 口头说明：算子的范数是上确界，不能确定能否取到，必须分「小于等于」与「大于等于」两端计算．

[^board-rewrite]: 3300 s 的板书是一整块重写，给出三例的完整计算．该块第一块的标题记作 $(C[a,b],\|\cdot\|_1)\to(C[a,b],\|\cdot\|_\infty)$，但所列分母为 $\max\limits_{a\le t\le b}|x(t)|$、结论为 $b-a$，与标题不一致；按分母与结论判定该块为 $\|\cdot\|_\infty\to\|\cdot\|_\infty$ 情形．

[^linearity-skip]: 3020 s 说明线性性的验证此前已讲过且过于简单，不再重写；3080 s 至 3460 s 的转写为无法还原的残句（「33333」「我想要100块」「What's the best?」），未纳入正文．

## 从连续到微分：本章目标

学完连续映射以后进入微分学．本课的目标是把数学分析中与微分、极值有关的性质移植到一般赋范空间[^chapter-goal]．

在数学分析中，极值点用导数刻画为驻点，即导数等于零的点．在赋范空间中同样可以讨论映射的极值，并把导数为零的条件写成算子方程[^euler-lagrange]．

## 有界线性算子空间

### 算子范数与有界线性算子

设 $X$、$Y$ 为赋范空间，$T:X\to Y$ 为线性映射．定义

$$
\|T\|=\sup_{\substack{x\in X\\ x\ne 0}}\frac{\|Tx\|_Y}{\|x\|_X}
$$

称之为 $T$ 的范数，即算子范数．

若存在 $M>0$ 使 $\|T\|\le M$，则称 $T$ 为有界线性算子．由算子范数的定义，对任意 $x\in X$ 有

$$
\|Tx\|_Y\le\|T\|\,\|x\|_X
$$

算子范数本身是范数，故以 $L(X,Y)$ 记 $X$ 到 $Y$ 的有界线性算子全体时，$(L(X,Y),\|\cdot\|)$ 为赋范空间[^LXY-definition]．

### 巴拿赫空间与基本列

完备的赋范空间称为巴拿赫空间，即 Banach 空间[^banach-definition]．

$L(X,Y)$ 中的列 $\{T_n\}_{n=1}^{+\infty}$ 称为基本列，若对任意 $\varepsilon>0$，存在 $N\in\mathbb{N}_+$，使得当 $n,m>N$ 时

$$
\|T_n-T_m\|<\varepsilon
$$

算子范数取在 $L(X,Y)$ 上，故此处的基本列是算子范数意义下的基本列[^cauchy-definition]．

### 定理

**定理** 设 $X$ 为赋范空间，$Y$ 为巴拿赫空间，则 $(L(X,Y),\|\cdot\|)$ 为巴拿赫空间[^theorem-statement]．

**证明** 只需证明 $L(X,Y)$ 完备，即 $L(X,Y)$ 中任一基本列都在 $L(X,Y)$ 中收敛[^proof-plan]．

设 $\{T_n\}_{n=1}^{+\infty}\subset L(X,Y)$ 为基本列，即对任意 $\varepsilon>0$，存在 $N\in\mathbb{N}_+$，使得当 $n,m>N$ 时

$$
\|T_n-T_m\|<\varepsilon
$$

**第一步：逐点得到基本列．** 固定 $x\in X$，考察 $Y$ 中的列 $\{T_n x\}_{n=1}^{+\infty}$．由算子范数的性质，

$$
\|T_n x-T_m x\|_Y=\|(T_n-T_m)x\|_Y\le\|T_n-T_m\|\,\|x\|_X<\varepsilon\|x\|_X
$$

$x$ 固定后 $\|x\|_X$ 是常数，右端为常数乘 $\varepsilon$，故 $\{T_n x\}$ 是 $Y$ 中的基本列[^pointwise-cauchy]．

**第二步：定义极限算子．** 由上一步，$\{T_n x\}$ 是 $Y$ 中的基本列；又 $Y$ 为巴拿赫空间，故 $\{T_n x\}$ 收敛于 $Y$ 中一点 $y$．令

$$
Tx:=y=\lim_{n\to+\infty}T_n x,\qquad x\in X
$$

先由 $T_n$ 把 $x$ 映入 $Y$，再由 $Y$ 的完备性取得极限，于是得到映射 $T:X\to Y$[^define-limit-operator]．

**第三步：$T$ 为线性映射．**[^proof-truncation]

::: fill
任取数 $\alpha,\beta$ 与 $x_1,x_2\in X$．由 $T$ 的定义及每个 $T_n$ 的线性性，

$$
\begin{aligned}
T(\alpha x_1+\beta x_2)&=\lim_{n\to+\infty}T_n(\alpha x_1+\beta x_2)\\
&=\lim_{n\to+\infty}\left(\alpha T_n x_1+\beta T_n x_2\right)=\alpha Tx_1+\beta Tx_2
\end{aligned}
$$

最后一步用 $Y$ 中加法与数乘对极限的连续性．故 $T$ 为线性映射．
:::

**第四步：$T$ 有界．**

::: fill
在基本列的定义中取 $\varepsilon=1$，得 $n_0\in\mathbb{N}_+$，使 $n>n_0$ 时 $\|T_n-T_{n_0}\|<1$，从而

$$
\|T_n\|\le\|T_{n_0}\|+1
$$

对任意 $x\in X$，由范数的连续性与上式，

$$
\|Tx\|_Y=\lim_{n\to+\infty}\|T_n x\|_Y\le\limsup_{n\to+\infty}\|T_n\|\,\|x\|_X\le\left(\|T_{n_0}\|+1\right)\|x\|_X
$$

故 $\|T\|\le\|T_{n_0}\|+1$，即 $T\in L(X,Y)$．
:::

**第五步：$T_n$ 在算子范数下收敛于 $T$．**

::: fill
任给 $\varepsilon>0$，取基本列定义中的 $N$．固定 $n>N$，对任意满足 $\|x\|_X\le 1$ 的 $x$ 与任意 $m>N$，

$$
\|(T_n-T)x\|_Y=\lim_{m\to+\infty}\|(T_n-T_m)x\|_Y\le\varepsilon
$$

对 $\|x\|_X\le 1$ 取上确界，得 $n>N$ 时 $\|T_n-T\|\le\varepsilon$，即 $T_n\to T$．
:::

**结论** 基本列 $\{T_n\}$ 在 $L(X,Y)$ 中有极限 $T$．故 $L(X,Y)$ 完备，从而是巴拿赫空间．$\square$

证明只用到 $Y$ 的完备性，$X$ 的完备性没有参与，$X$ 只需是赋范空间．

[^chapter-goal]: 转写 [3680–3760 s] 说明本课与此前课程走两条路，本课要在一般赋范空间中表述数学分析里连续、可微等性质，并落到极值等分析应用上．人名与课程名的转写受损，此处只保留内容指向．

[^euler-lagrange]: 转写 [3780 s] 作「对应的相量来说是一个泛函的一个库朗朗朗的方程」，原词无法完全还原；据「泛函的极值」「导数为零」的语境，应指变分问题中的 Euler–Lagrange 方程．同一处「它的围腔可导」是「Fréchet 可导」的识别错误，指该点 Fréchet 可微．

[^LXY-definition]: 转写 [3620 s] 作「这个地方就是个傅氏空间」，指赋范空间；板书在 3600 s 给出「$(L(X,Y),\|\cdot\|)$ 为赋范空间」．课上先前曾把 $L(X,Y)$ 说成 $X$ 到 $Y$ 的所有线性映射的全体；算子范数只对有界线性算子取有限值，否则 $\|T\|$ 可能为 $+\infty$，$(L(X,Y),\|\cdot\|)$ 不再是赋范空间，故本定理中的 $L(X,Y)$ 取有界线性算子全体．

[^banach-definition]: 转写 [3860 s] 作「完备的希尔伯特空间就是完备的空间」，「希尔伯特空间」是识别错误；定义是完备的赋范空间称为巴拿赫空间．

[^cauchy-definition]: 转写 [3880–3900 s] 把 $\varepsilon$ 记作「x」，把 $N$ 记作「一个大于 0，属于这个正的自然数」，把 $n,m>N$ 记作「n m 大于大于 10」，把 $\|T_n-T_m\|<\varepsilon$ 记作「小于 2 强」；按基本列的标准定义改写，板书在 3900 s 给出同一条件的开头．

[^theorem-statement]: 转写 [3640 s] 只给出「若 $Y$ 为巴拿赫空间」，定理结论在 [3660 s] 受损；由 [3860 s]「只要证明这个空间完备」与 [3920 s]「存在 $T\in L(X,Y)$」确定结论为 $(L(X,Y),\|\cdot\|)$ 为巴拿赫空间．[3660 s] 另有残句「12，12，12 这个算是算有评介啊，不然怎么算数？也是 8」，无法还原，与定理陈述无关．

[^proof-plan]: 完备性相对算子范数而言：需证任一基本列 $\{T_n\}$ 存在 $T\in L(X,Y)$，且 $\|T_n-T\|\to 0$（[3920–3940 s]）．转写 [3940 s] 作「是 850」，指回到 $Y$ 中取极限，即把算子作用于 $x$ 后在 $Y$ 中讨论．

[^pointwise-cauchy]: 转写 [4000–4040 s] 作「t r x 减去 t m 这个 r x」「可数列」「为累积的终端，为 y 终端，基本结束吧」；据上下文为 $\|T_n x-T_m x\|_Y\le\|T_n-T_m\|\,\|x\|_X$ 及「$\{T_n x\}$ 是 $Y$ 中的基本列」．[4080 s] 的「小于一个固定的数乘以 epsilon」即 $\varepsilon\|x\|_X$．

[^define-limit-operator]: 转写 [4100–4140 s] 作「它既然违反了公约」「先通过 tx 乘积班练」；据上下文为「$Y$ 既然是完备的」与「$T_n x$ 是基本列」．

[^proof-truncation]: 转写 [4160–4180 s] 开始验证 $T$ 为线性映射，在「他是不是可以是不是线性」处截断，第三步至第五步按标准论证补全：线性性用每个 $T_n$ 的线性性与 $Y$ 中极限的线性性；有界性用基本列定义取 $\varepsilon=1$ 得 $\|T_n\|\le\|T_{n_0}\|+1$；范数收敛用 $\|(T_n-T)x\|_Y=\lim_m\|(T_n-T_m)x\|_Y$ 对 $\|x\|_X\le 1$ 取上确界．

# 线性算子的完备性与连续性

## 算子空间 $L(X,Y)$ 的完备性

### 定理的陈述

记 $L(X,Y)$ 为 $X$ 到 $Y$ 的线性映射全体，其上赋算子范数

$$
\|T\|=\sup_{\substack{x\in X\\ x\ne 0}}\frac{\|Tx\|_Y}{\|x\|_X}
$$

**定理** 设 $X$ 为赋范空间，$Y$ 为巴拿赫空间，则 $L(X,Y)$ 在算子范数下完备，即为巴拿赫空间[^lxy-scope]．

### 证明

设 $\{T_n\}_{n=1}^{+\infty}\subset L(X,Y)$ 为基本列[^t-index]，即

$$
\|T_n-T_m\|\to 0\quad(n,m\to+\infty)
$$

也就是说：对任意 $\varepsilon>0$，存在 $N$，当 $n,m>N$ 时 $\|T_n-T_m\|<\varepsilon$．要证存在 $T\in L(X,Y)$，使 $\|T_n-T\|\to 0$．

**第一步：逐点极限与 $T$ 的定义**．

对任意 $x\in X$，由 $T_n-T_m$ 的线性性与算子范数的定义（$x=0$ 时两端均为 $0$），

$$
\|T_nx-T_mx\|_Y=\|(T_n-T_m)x\|_Y\le\|T_n-T_m\|\,\|x\|_X
$$

$x$ 固定时 $\|x\|_X$ 是常数，故 $\{T_nx\}$ 是 $Y$ 中的基本列[^board-gap-4200][^board-gap-4500]．$Y$ 是巴拿赫空间，故存在 $y\in Y$ 使 $T_nx\to y$．令

$$
Tx=\bar y=\lim_{n\to+\infty}T_nx
$$

则 $T$ 是 $X$ 到 $Y$ 的映射．{+$x$ 给定时上述极限唯一，故 $T$ 在每点的取值确定．+}

**第二步：$T$ 是线性映射**．

对任意 $\alpha,\beta$ 与 $x_1,x_2\in X$，

$$
T(\alpha x_1+\beta x_2)=\lim_{n\to+\infty}T_n(\alpha x_1+\beta x_2)=\lim_{n\to+\infty}\left(\alpha T_nx_1+\beta T_nx_2\right)=\alpha Tx_1+\beta Tx_2
$$

第一个等号用 $T$ 的定义，第二个等号用每个 $T_n$ 的线性性，第三个等号用极限的线性性．故 $T$ 是线性映射．(①)

**第三步：$T$ 有界**．

在基本列条件中取 $\varepsilon=1$[^epsilon-one]：存在 $N$，当 $n,m>N$ 时 $\|T_n-T_m\|<1$．固定 $n_0>N$，则当 $n>N$ 时 $\|T_n-T_{n_0}\|<1$．于是

$$
\|T_n\|\le\|T_n-T_{n_0}\|+\|T_{n_0}\|\le\|T_{n_0}\|+1,\qquad n>N
$$

{+第一个不等号取自 $\|T_n\|=\|T_n-T_{n_0}+T_{n_0}\|\le\|T_n-T_{n_0}\|+\|T_{n_0}\|$．+}

又范数映射连续，故 $T_nx\to Tx$ 蕴含 $\|T_nx\|_Y\to\|Tx\|_Y$，于是

$$
\|Tx\|_Y=\lim_{n\to+\infty}\|T_nx\|_Y\le\lim_{n\to+\infty}\|T_n\|\,\|x\|_X\le\left(\|T_{n_0}\|+1\right)\|x\|_X
$$

{+上式中间的极限存在：由 $\bigl|\|T_n\|-\|T_m\|\bigr|\le\|T_n-T_m\|$ 知 $\{\|T_n\|\}$ 也是基本列，在 $\mathbb{R}$ 中收敛；末一个不等号对一切 $n>N$ 成立，故过渡到极限仍成立．+}

对 $x\ne 0$ 比较两边并取上确界，得

$$
\|T\|\le\|T_{n_0}\|+1<+\infty
$$

故 $T$ 是有界线性算子．(②)

**第四步：算子范数的收敛**．

任给 $\varepsilon>0$，取基本列条件中的 $N$：当 $n,m>N$ 时 $\|T_n-T_m\|<\varepsilon$．于是对 $x\ne 0$，

$$
\frac{\|T_nx-T_mx\|_Y}{\|x\|_X}\le\|T_n-T_m\|<\varepsilon
$$

固定 $n>N$，令 $m\to+\infty$．由 $T_mx\to Tx$、范数的连续性与极限保序，得

$$
\frac{\|T_nx-Tx\|_Y}{\|x\|_X}\le\varepsilon
$$

此式对一切 $x\in X$，$x\ne 0$ 成立．$T_n-T$ 是线性算子，按其算子范数的定义取上确界[^sup-step]：

$$
\|T_n-T\|=\sup_{\substack{x\in X\\ x\ne 0}}\frac{\|(T_n-T)x\|_Y}{\|x\|_X}\le\varepsilon,\qquad n>N
$$

故 $\|T_n-T\|\to 0$ $(n\to+\infty)$．

**结论**．由 (①) 与 (②)，$T$ 既线性又有界，故 $T\in L(X,Y)$；又 $\|T_n-T\|\to 0$．因此 $L(X,Y)$ 中任一基本列都在 $L(X,Y)$ 内收敛，$L(X,Y)$ 完备．

## 线性算子的连续性

### 在一点连续的定义

设 $X,Y$ 为赋范空间，$T:X\to Y$ 为线性算子，$x_0\in X$．称 $T$ 在 $x_0$ 处连续，若对 $X$ 中任一序列 $\{x_n\}$，

$$
x_n\to x_0\ \bigl(\|x_n-x_0\|_X\to 0\bigr)\ \Longrightarrow\ Tx_n\to Tx_0\ \bigl(\|Tx_n-Tx_0\|_Y\to 0\bigr)
$$

连续是局部概念，故定义先给在一点 $x_0$ 处；此处 $x_0$ 与 $x_n$ 都取自 $X$[^continuity-terms]．

[^lxy-scope]: 板书记 $L(X,Y)=\{X \text{ 到 } Y \text{ 的所有线性映射的全体}\}$，口头又称其为「有界线性算子的全体」．两者在本题语境下一致：算子范数有限即有界，而定理的结论 $\|T\|\le\|T_{n_0}\|+1$ 正保证了这一点，故极限算子属于 $L(X,Y)$ 且其范数有意义．

[^t-index]: 转写中「T 尔」「7n」「7」分别指 $T_n$ 与 $T$，「127 是有界的」应为「$T$ 是有界的」（4200.000s--4300.000s）；正文统一记 $T_n$ 与 $T$．

[^board-gap-4200]: 板书识别缺口，起止时间 4200.000s--4220.000s：该增量只识别出「对有」「$0(n\to+\infty)$」「$\le\|T_n-T_m\|\|x\|_X$」，不等式的左端缺失；据同一时段「$T_n$ 减 $T_m$ 的范数」的口述，补为 $\|T_nx-T_mx\|_Y=\|(T_n-T_m)x\|_Y\le\|T_n-T_m\|\|x\|_X$．

[^board-gap-4500]: 板书识别缺口，起止时间 4500.000s--4520.000s：增量首段的「取 $\{x_n\}$，$m>n$ 时有」「④」「$\{y_n\}\subset Y$」「$Y)$ 为基本列」均为截断片段，无法逐字还原；可确认的只有 $\{T_nx\}$ 为 $Y$ 中基本列与 $\|T_n-T_m\|\to0$ 两条，正文据此写出．

[^epsilon-one]: 转写 4340.000s--4480.000s 作「他的基本念吧，是幸终取等于 1」「这个 t 来等于 1/2，因为有下角标，1 加上一个 t 的」「小于等于 4，现在他，现在 1」，均为识别错误；据板书「在 ④ 中取 $\varepsilon=1$」「$\|T_n-T_{n_0}\|<1\Rightarrow\|T_n\|\le\|T_{n_0}\|+1$」，复原为在基本列条件中取 $\varepsilon=1$，得 $\|T_n\|\le\|T_{n_0}\|+1$ 与 $\|T\|\le\|T_{n_0}\|+1$．

[^sup-step]: 转写 4640.000s--4660.000s 的「$T_n$ 减 $T$ 等于 sup，$x$ 属于大 $X$，$x$ 不等于」「这个小 $x$ 等于 $x^6Y$」分别为算子范数的定义式与 $\le\varepsilon\|x\|_X$；取上确界一步的依据是 $T_n-T$ 为线性算子．

[^continuity-terms]: 转写 4740.000s--4780.000s 把「赋范空间 $Y$」「线性算子」「连续性」分别记为「5y」「零射」「延续性」，据上下文正名；「$x$ 趋 $x_0$」按段末「$x_n$ 减去 $x_0$」应为 $x_n\to x_0$，即 $\|x_n-x_0\|_X\to 0$．

## 线性算子的连续性

### 连续性的定义

设 $X$、$Y$ 为赋范空间，$T:X\to Y$ 为线性算子．称 $T$ 在点 $x_0\in X$ 处连续，若当 $x_n\to x_0$，即 $\|x_n-x_0\|_X\to 0$ 时，有 $Tx_n\to Tx_0$，即 $\|Tx_n-Tx_0\|_Y\to 0${+；等价地，对任意 $\varepsilon>0$ 存在 $\delta>0$，当 $\|x-x_0\|_X<\delta$ 时 $\|Tx-Tx_0\|_Y<\varepsilon$+}．

连续是局部概念，定义只涉及 $x_0$ 附近的情形[^continuity-form]．

### 一点连续与处处连续等价

**定理** 设 $X$、$Y$ 为赋范空间，$T:X\to Y$ 为线性算子，$x_0\in X$．则 $T$ 在 $x_0$ 处连续当且仅当 $T$ 在 $X$ 上处处连续．

**证明**

（1）处处连续推出一点连续．$T$ 在 $X$ 上连续是一般情形，在 $x_0$ 处连续是特殊情形，一般情形成立即特殊情形成立．

（2）一点连续推出处处连续．只需证明 $T$ 在 0 处连续即蕴含 $T$ 在任意点 $x_0$ 处连续，再证明任一点连续蕴含 0 处连续．

先设 $T$ 在 0 处连续．任取 $x_0\in X$ 与满足 $\|x_n-x_0\|_X\to 0$ 的点列，令 $h_n=x_n-x_0$，则 $\|h_n\|_X\to 0$．由 $X$ 为线性空间，对加法与数乘封闭，故 $h_n\in X$，且 $x_0+h_n\in X$[^translation]．由 $T$ 的线性，
$$
Tx_n-Tx_0=T(x_0+h_n)-Tx_0=Th_n,
$$
右端按 0 处连续收敛于 $T0$．由线性性
$$
T0=T(0\cdot 0)=0\cdot T0=0,
$$
故 $\|Tx_n-Tx_0\|_Y=\|Th_n\|_Y\to 0$，即 $Tx_n\to Tx_0$．于是 $T$ 在 $x_0$ 处连续．

再设 $T$ 在某点 $x_0$ 处连续．任取满足 $\|h_n\|_X\to 0$ 的点列，令 $x_n=x_0+h_n$，则 $x_n\to x_0$．由 $x_0$ 处连续，$Tx_n\to Tx_0$，即 $Tx_0+Th_n\to Tx_0$，从而 $\|Th_n\|_Y\to 0$，故 $T$ 在 0 处连续．

（3）综上，线性算子的连续性可由任一点的连续性推出，且每一点的连续性均可由 0 处连续性推出[^one-point]．

### 有界与连续等价

**有界线性算子的含义** 称线性算子 $T:X\to Y$ 有界，若存在 $M>0$，使
$$
\|Tx\|_Y\le M\|x\|_X,\qquad x\in X
$$
等价地，$\|T\|\le M$．

**定理** 设 $X$、$Y$ 为赋范空间，$T:X\to Y$ 为线性算子．则 $T$ 连续当且仅当 $T$ 有界．以 $C(X,Y)$ 记 $X$ 到 $Y$ 的连续映射全体，则对线性算子，
$$
T\in C(X,Y)\iff T\ \text{为有界算子}
$$

**证明（有界推出连续）** 设 $\|Tx\|_Y\le M\|x\|_X$ 对一切 $x\in X$ 成立，其中 $M>0$．任取 $x_n\to x_0$，由线性性与算子范数的定义，
$$
\|Tx_n-Tx_0\|_Y=\|T(x_n-x_0)\|_Y\le\|T\|\,\|x_n-x_0\|_X\le M\|x_n-x_0\|_X
$$
右端趋于 0，故 $\|Tx_n-Tx_0\|_Y\to 0$，即 $T$ 连续．

**证明（连续推出有界）** 用反证法，设有界性不成立．若存在某个 $N\in\mathbb{N}_+$ 使 $\|Tx\|_Y\le N\|x\|_X$ 对一切 $x\in X$ 成立，则 $T$ 有界，与假设矛盾．故对每个 $n\in\mathbb{N}_+$ 都存在 $x_n\in X$，使
$$
\|Tx_n\|_Y\ge n\|x_n\|_X
$$
课上采用非严格不等式，与严格不等式同样导出矛盾[^bounded-negation]．由 $x_n$ 的取法知 $\|x_n\|_X\ne 0$．

::: fill
把正的实系数 $\dfrac{1}{n\|x_n\|_X}$ 移入范数号，用齐次性 $\|T(\lambda x)\|_Y=|\lambda|\,\|Tx\|_Y$ 得
$$
\left\|T\left(\frac{x_n}{n\|x_n\|_X}\right)\right\|_Y=\frac{\|Tx_n\|_Y}{n\|x_n\|_X}\ge 1,\qquad
\left\|\frac{x_n}{n\|x_n\|_X}\right\|_X=\frac{1}{n}
$$
记 $h_n=\dfrac{x_n}{n\|x_n\|_X}$，则 $\|h_n\|_X=\dfrac{1}{n}\to 0$．由 $T$ 在 0 处连续与 $T0=0$，得 $\|Th_n\|_Y\to 0$，与 $\|Th_n\|_Y\ge 1$ 矛盾．因此 $T$ 有界．[^bounded-fill]
:::

**结论** 对线性算子，「有界」、「在 $X$ 上连续」、「在一点连续」三者等价[^bounded-cont]．

[^continuity-form]: 转写 4800 秒处作「$x_n$ 减去 $x_0$ 它大于 1/2 的区域里面」，量词无法还原；正文按 4800 秒板书 $\|x_n-x_0\|_X\to 0$ 与 $\|Tx_n-Tx_0\|_Y\to 0$ 的序列形式写出，并补入等价的 $\varepsilon$-$\delta$ 形式．

[^translation]: 转写 5080 秒处说明对 $X$ 中元素作平移后仍落在 $X$ 内，理由为线性空间对加法封闭；转写 5100 秒处「吊粒，吊粒，这是线粒吧，线粒就是粒粒」不可还原，应为「线性空间」的口误，此处不作引用．

[^one-point]: 转写 4900--5060 秒的证明只完整给出了 0 处连续推出任一点连续的一段，反方向（一点连续推出 0 处连续）按同一平移动手补写；转写 5060 秒处「因为一一一年的嘛」为「线性」的误识，指 $T0=0$ 由线性性得出．

[^bounded-negation]: 转写 5300--5340 秒把「有界算子」识为「有介算」「有限算子」，把条件识为「$\|Tx_n\|$ 大于等于 $n$」；正文按有界性不成立的标准表述写为 $\|Tx_n\|_Y\ge n\|x_n\|_X$，即取 $M=n$ 时的否定形式．

[^bounded-cont]: 转写 5240--5260 秒称「如果它是连续的那一定是有界算」，转写 5560 秒处收束为「有界就是连续，连续就有界，连续就是在一点连续」；正文只采用核心范围（5140--5380 秒）内的两个方向，并以后者为等价性的总结．

[^bounded-fill]: 核心范围录音止于 5380 秒把系数 $\frac{1}{n\|x_n\|_X}$ 移入范数号的一步（「根据范数的性质，把这个拿出来」）；此后取范数得 $\frac{1}{n}\to 0$、由 0 处连续得 $Th_n\to 0$ 并与「$\ge 1$」矛盾的两步按标准论证补全，标为补入内容．

# 赋范空间上的有界线性算子与微分

## 有界线性算子空间 $L(X,Y)$

### 记号

$C(X,Y)$ 表示 $X$ 到 $Y$ 的连续映射全体．$X$ 到 $Y$ 的有界线性算子全体记作 $L(X,Y)$，其上取算子范数

$$\|T\|=\sup_{\substack{x\in X\\ x\neq0}}\frac{\|Tx\|_Y}{\|x\|_X}.$$

有界线性算子与连续线性算子是一回事，判定见下一定理[^lxy-notation]．

### 完备性的收尾

**定理** 设 $X$ 为赋范空间，$Y$ 为 Banach 空间，则 $L(X,Y)$ 在算子范数下完备，即为 Banach 空间．

**证明（续）** 设 $\{T_n\}\subset L(X,Y)$ 为基本列，令 $Tx=\lim\limits_{n\to+\infty}T_n x$．此前已证 $T$ 为线性映射且 $T$ 有界，即 $T\in L(X,Y)$．余下证明在算子范数意义下 $T_n\to T$．

由 $\{T_n\}$ 为基本列，对任意 $\varepsilon>0$ 存在 $N$，当 $n,m>N$ 时

$$\|T_n-T_m\|\le\varepsilon.$$

对任意 $x\neq0$，由算子范数的定义

$$\|T_n x-T_m x\|_Y\le\|T_n-T_m\|\,\|x\|_X\le\varepsilon\|x\|_X.$$

固定 $n$，令 $m\to+\infty$．范数连续，故 $\|T_n x-T_m x\|_Y\to\|T_n x-Tx\|_Y$，于是

$$\|(T_n-T)x\|_Y=\|T_n x-Tx\|_Y\le\varepsilon\|x\|_X.$$

把 $\dfrac{1}{\|x\|_X}$ 移入比值，即对 $x\neq0$ 除以 $\|x\|_X$，得

$$\frac{\|(T_n-T)x\|_Y}{\|x\|_X}\le\varepsilon.$$

右端与 $x$ 无关，对一切 $x\neq0$ 取上确界：

$$\|T_n-T\|=\sup_{\substack{x\in X\\ x\neq0}}\frac{\|(T_n-T)x\|_Y}{\|x\|_X}\le\varepsilon.$$

故 $\|T_n-T\|\to0$，即 $T_n$ 依算子范数收敛于 $T$．结合 $T\in L(X,Y)$，$L(X,Y)$ 完备[^completeness-recap]．

### 线性算子连续与有界等价

**定理** 设 $T:X\to Y$ 为线性算子．则 $T$ 连续当且仅当 $T$ 为有界线性算子，即

$$T\in C(X,Y)\iff \|T\|<+\infty.$$

**证明**

（$\Leftarrow$）设有界，即存在 $M>0$ 使 $\|T\|\le M$．若 $x_n\to x_0$，则

$$\|Tx_n-Tx_0\|_Y=\|T(x_n-x_0)\|_Y\le\|T\|\,\|x_n-x_0\|_X\le M\|x_n-x_0\|_X\to0.$$

故 $Tx_n\to Tx_0$，$T$ 连续．

（$\Rightarrow$）反证法．设 $T$ 不是有界算子，则对每个 $n\in\mathbb{N}$ 存在 $x_n\in X$，使

$$\|Tx_n\|_Y\ge n\|x_n\|_X.$$

{+若 $x_n=0$，该式两边同为零，不能反映无界性，故取 $x_n\neq0$．+}

令 $z_n=\dfrac{x_n}{n\|x_n\|_X}$．$T$ 线性，数乘可提出范数外，故

$$\|z_n\|_X=\frac{\|x_n\|_X}{n\|x_n\|_X}=\frac{1}{n}\to0,$$

即 $z_n\to0$．设 $T$ 连续，则 $T$ 在 $0$ 处连续，而 $T0=0$[^t-zero]，于是

$$\|Tz_n\|_Y\to\|T0\|_Y=0.$$

另一方面，由 $T$ 线性与 $\|Tx_n\|_Y\ge n\|x_n\|_X$，

$$\|Tz_n\|_Y=\left\|T\Big(\frac{x_n}{n\|x_n\|_X}\Big)\right\|_Y=\frac{\|Tx_n\|_Y}{n\|x_n\|_X}\ge1.$$

于是 $1\le\|Tz_n\|_Y\to0$，矛盾．故 $T$ 有界．$\square$

**注** 对线性算子，有界、连续、在某一点连续三者等价．在 $0$ 处连续即可推出处处连续[^continuity-at-point]：

{+设 $T$ 在 $x_0$ 处连续，$x_n\to x$，则 $x_n-x+x_0\to x_0$，故 $Tx_n-Tx=T(x_n-x+x_0)-Tx_0\to0$．+}

## 赋范空间上的微分

### 与线性算子讨论的区别

此前讨论的算子 $T$ 都是线性的．讨论微分时不再要求映射线性，$f$ 是一般映射，定义域与值域仍为赋范空间．

### 可微与 Fréchet 导数

**定义** 设 $X$、$Y$ 为赋范空间，$E\subset X$ 为开集，$f:E\to Y$ 为映射．若存在有界线性算子 $A\in L(X,Y)$，使对一切 $x\in E$ 与满足 $x+h\in E$ 的 $h\in X$ 成立

$$f(x+h)-f(x)=Ah+r(x,h),$$

其中 $r(x,h)\in Y$，且

$$\lim_{\|h\|_X\to0}\frac{\|r(x,h)\|_Y}{\|h\|_X}=0,$$

则称 $f$ 在 $x$ 处可微（可导）．此时称 $A$ 为 $f$ 在 $x$ 处的 Fréchet 导数，记作 $f'(x)$；称线性映射 $A$ 在 $h$ 处的值 $Ah$ 为 $f$ 在 $x$ 处的微分[^frechet-definition]．

定义中各部分的归属需要分清：

（1）$f(x+h)-f(x)\in Y$，$Ah\in Y$，$r(x,h)\in Y$．减法在 $Y$ 中进行，因为 $Y$ 是线性空间．

（2）$x+h\in X$ 由 $X$ 是线性空间保证．

（3）增量 $h$ 是 $X$ 中的元素，不一定是数；误差项 $r$ 同时依赖 $x$ 与 $h$．

（4）极限式中 $h\neq0$，比值 $\dfrac{\|r(x,h)\|_Y}{\|h\|_X}$ 是 $Y$ 中元素范数与 $X$ 中元素范数之比．

（5）$A$ 要求为有界线性算子；$f$ 本身不必线性，也不必满足任何有界性条件．

（6）$E$ 取开集，是为了保证 $x$ 的邻近点都在 $E$ 内：对每个 $x\in E$，当 $\|h\|_X$ 充分小时 $x+h\in E$，从而 $f(x+h)$ 有意义[^open-domain]．

这个定义只用到两个空间的线性结构与范数，不依赖定义域、值域的具体形态[^example-lead]．

[^lxy-notation]: 板书 5400.000s 记 $T\in C(X,Y)\Leftrightarrow T$ 为有界算子；转写 5640.000s 的「我们的全体，记为 $L(X,Y)$」承接线性算子空间的完备性讨论．板书另处把 $L(X,Y)$ 写作 $X$ 到 $Y$ 的线性映射全体，完备性定理讨论的是其中有界（即连续）的部分，本笔记按此理解．

[^completeness-recap]: 线性性与有界性两步在本段录音之前完成，板书 4500.000s 处记为①②；本段自「令 $m\to+\infty$」起接续，给出范数收敛的收尾．「把 $\|x\|_X$ 分之一拿到里面去」指把除法并入上确界的比值（转写 5400.000s--5420.000s）．

[^t-zero]: 转写 5480.000s--5520.000s 把 $T0$ 识别为「70」「700」，据「两倍的 $T0$ 等于 $T0$」的推理应为 $T0=0$．讲授称此步未证，正文补出：由 $T0=T(0+0)=T0+T0$ 得 $T0=0$．

[^continuity-at-point]: 讲授 5560.000s 称对线性算子「连续就是在一点连续」，未展开；正文补出一行推导．

[^frechet-definition]: 转写 5700.000s--5940.000s 中「范函数间」为「赋范空间」，「fresh 导数」为 Fréchet 导数，「折乘」「携乘」等词无法还原；该段未取得板书增量，定义按标准形式整理，「微分」一名取自转写 5940.000s「这个线性映射 $Ah$ 称为 $f$ 在 $x$ 处的微分」．

[^open-domain]: 讲授 5980.000s 提出「为什么要开集」，其回答在 6000.000s：开集保证 $x$ 周围都是内点，即 $\|h\|$ 充分小时 $x+h\in E$．

[^example-lead]: 讲授 5960.000s--5980.000s 只引出「回到 $C[a,b]$」的例子并追问定义域取开集的理由，尚未给出映射的具体形式，例题内容不在本段范围内．

## 赋范空间上映射的微分

### 可微的定义与判定

设 $X$、$Y$ 为赋范空间，$E\subset X$ 为开集，$x\in E$，$f:E\to Y$ 为映射．$E$ 取开集，是为保证 $x$ 是内点：$\|h\|_X$ 充分小时 $x+h$ 仍属于 $E$，$f(x+h)$ 才有意义[^domain-open]．

若存在有界线性算子 $A\in L(X,Y)$，使

$$
f(x+h)-f(x)=Ah+r(x,h),
$$

且余项满足

$$
\frac{\|r(x,h)\|_Y}{\|h\|_X}\to0\qquad(h\to0,\ h\neq0),
$$

则称 $f$ 在 $x$ 处可微，亦称可导；$A$ 称为 $f$ 在 $x$ 处的 Fréchet 导数，$Ah$ 称为 $f$ 在 $x$ 处的微分[^frechet-terms]．$Ah$ 是增量的线性主部，$r(x,h)$ 是比 $\|h\|_X$ 高阶的无穷小．

按此定义判定可微，分两步：

1. 指出增量中的线性主部，确认 $h\mapsto Ah$ 是有界线性算子；
2. 把剩下的余项除以 $\|h\|_X$，验证其趋于 $0$．

### 例题：平方型变上限积分算子

**题目** 设 $a<b$，取 $X=Y=C[a,b]$，两者都赋 $\|\cdot\|_\infty$，定义

$$
(Tx)(t)=\int_a^t x(s)^2\,ds,\qquad t\in[a,b].
$$

（1）说明 $T$ 是 $C[a,b]\to C[a,b]$ 的映射，且不是线性算子；（2）求 $T$ 在任意 $x\in C[a,b]$ 处的微分，并验证 $T$ 在 $x$ 处可微[^example-setting]．

**思路** 直接计算增量 $T(x+h)-Tx$．被积函数 $(x(s)+h(s))^2$ 展开后，$x(s)^2$ 项与被减的积分相消，剩下关于 $h$ 的一次项 $\int_a^t2x(s)h(s)\,ds$ 与二次项 $\int_a^t h(s)^2ds$．$x$ 固定时，一次项给出 $h$ 的有界线性算子；二次项按 $\|\cdot\|_\infty$ 估计后是 $\|h\|_\infty$ 的二阶量，除以 $\|h\|_\infty$ 即趋于 $0$[^expansion]．

**解答**

（1）$x\in C[a,b]$ 时 $x^2$ 连续，变上限积分 $t\mapsto\int_a^t x(s)^2ds$ 连续可导，故 $Tx\in C[a,b]$．$T$ 不是线性算子：{+取 $x\equiv1$，则 $(T(2x))(t)=\int_a^t4\,ds=4(t-a)$，而 $2(Tx)(t)=2\int_a^t1\,ds=2(t-a)$，在 $t>a$ 处两者不等．+}[^nonlinearity]

（2）对 $t\in[a,b]$ 与 $h\in C[a,b]$，

$$
T(x+h)(t)-(Tx)(t)=\int_a^t\bigl(x(s)+h(s)\bigr)^2ds-\int_a^t x(s)^2ds=\int_a^t2x(s)h(s)\,ds+\int_a^t h(s)^2ds .
$$

固定 $x$，令

$$
(Ah)(t)=2\int_a^t x(s)h(s)\,ds,\qquad (r(x,h))(t)=\int_a^t h(s)^2\,ds,\qquad t\in[a,b].
$$

于是 $T(x+h)-Tx=Ah+r(x,h)$．

第一步，线性主部．$x$ 固定后，$h\mapsto Ah$ 对 $h$ 保持加法与数乘，是线性映射；$Ah\in C[a,b]$．有界性：

::: fill
$$
\|Ah\|_\infty=\max_{a\le t\le b}\left|2\int_a^t x(s)h(s)\,ds\right|\le2\int_a^b|x(s)h(s)|\,ds\le2(b-a)\|x\|_\infty\|h\|_\infty .
$$

右端与 $t$ 无关，故 $A$ 有界，且 $\|A\|\le2(b-a)\|x\|_\infty$，此界与 $h$ 无关[^bounded-a]．
:::

第二步，余项估计[^remainder]．对任意 $t\in[a,b]$，

$$
\bigl|(r(x,h))(t)\bigr|=\left|\int_a^t h(s)^2ds\right|\le\int_a^t\|h\|_\infty^2ds\le(b-a)\|h\|_\infty^2,
$$

右端与 $t$ 无关，故

$$
\|r(x,h)\|_\infty\le(b-a)\|h\|_\infty^2,\qquad \frac{\|r(x,h)\|_\infty}{\|h\|_\infty}\le(b-a)\|h\|_\infty\to0\quad(\|h\|_\infty\to0).
$$

**结论**．$A$ 是有界线性算子，余项与 $\|h\|_\infty$ 之比趋于 $0$，故 $T$ 在 $x$ 处可微．记 $A=dT_x$，则微分为

$$
(dT_xh)(t)=2\int_a^t x(s)h(s)\,ds,\qquad h\in C[a,b],\ t\in[a,b].
$$

**小结**

- $T$ 不是线性算子，仍在每点 $x$ 处可微．线性性不是可微性的前提，只是主部 $Ah$ 必须具备的性质．
- 微分随点变化：$dT_x$ 的被积函数含 $x(s)$，不同的 $x$ 给出不同的有界线性算子，且 $\|dT_x\|\le2(b-a)\|x\|_\infty$．

## 脚注

[^domain-open]: 转写 [6000 s] 作「要开启的目的是为了保证这个点它周围的它都是内点」，指 $E$ 取开集以保证 $x$ 为内点；同处「这只是为了增加那个时间」「我现在是暂时先不动」无法还原，正文不引用．可微的定义在本段之前给出，此处只记录本例用到的形式．

[^frechet-terms]: 转写 [5920 s] 作「fresh 导数」，即 Fréchet 导数（弗雷歇导数）；同处「这个线性增长」指增量中的线性主部，正文写作 $Ah$ 并称其为微分．

[^example-setting]: 转写 [6020 s]「$t$ 留 $x$」「$t$ 的话是属于 $c$ 域」对应 $(Tx)(t)=\int_a^t x(s)^2ds$ 与 $Tx\in C[a,b]$；[6040 s]「它是不是可逆的」据随后对线性主部与余项的两步验证，应为「是不是可微的」．[6040 s] 另称「刚才我们选的那个线性算子是直接积范数」，指此前 $C[a,b]$ 上的算子 $\int_a^t x(s)\,ds$，本例把被积函数改为 $x(s)^2$．

[^nonlinearity]: 讲授 [6040 s] 只说「它显然这不是个线性变换」，未给验算；正文以 $x\equiv1$ 与常数 $2$ 的取值比对补出．

[^expansion]: 转写 [6060 s–6080 s]「等于 $a$ 到 $t$，$x$ 加 $h$ 的平方 $ds$，减去 $a$ 到 $t$，$x(s)$ 的平方 $ds$」「打开完了之后……跟着这个基本线性就把它消掉了」即展开 $(x(s)+h(s))^2$ 后 $x(s)^2$ 项相消，余下 $2\int_a^t x h+\int_a^t h^2$；同处「$2a$ $t$ $x$ $s$ $h$ $s$ $ds$」的「$a$」是积分号下限量词的口误．

[^bounded-a]: 讲授 [6140 s–6160 s] 强调 $x$ 固定，故 $h\mapsto Ah$ 是线性映射，并称其为「有界线性映射」（转写「有些线性映射」）；同处「大家自己回去算一算」把有界性验算留给学生，正文补出 $\|A\|\le2(b-a)\|x\|_\infty$．

[^remainder]: 转写 [6180 s–6200 s]「把这个 $h(s)$ 的平方的 $L^\infty$，就是 maximum 提到外面去」「你们积分的话，了不起是 $b-a$」「这个极限小于等于 $b-a$ 括号乘以这个 $h$ 平方，平方和上面消掉一个」按 $\|r\|_\infty\le(b-a)\|h\|_\infty^2$ 与比值趋于 $0$ 整理；「还有一个，他刚刚是趋近」指消去后余下一个因子 $\|h\|_\infty\to0$．