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
