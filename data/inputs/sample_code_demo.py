# 动量因子回测：过去 20 日累计收益
import numpy as np
import matplotlib.pyplot as plt

# 模拟一段行情，计算 20 日动量
rng = np.random.default_rng(42)
prices = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, 120)))
momentum = prices[20:] / prices[:-20] - 1

print(f"期末价格: {prices[-1]:.2f}")
print(f"20 日动量: {momentum[-1]:.2%}")

plt.figure(figsize=(6, 4))
plt.plot(prices, label="price", color="#4DA3FF")
plt.title("Simulated Price Series")
plt.legend()
