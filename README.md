> 本分支以团队提供的 **nova723** 为程序基准，保留回归测试脚本。版本来源、验证结果和同步例外见 [NOVA723_BASELINE.md](NOVA723_BASELINE.md)，运行说明见 [regression/README.md](regression/README.md)。

cd /home/.../nova
```
cmake . -B build -DNOVA_BUILD_EXAMPLES=ON -DNOVA_BUILD_TESTS=OFF -DCMAKE_BUILD_TYPE=Release
cmake --build build
cmake --install build --prefix deploy
```

## 从 Python 选择联仿算法

`NovaEngine` 的 `algorithm` 参数适用于 `structure` 和 `ssp_path` 两种入口。省略时使用并行固定步长。

```python
from nova_sim_py import NovaEngine

# structure 已添加 source 和 sink，并且已建立模型间的连接。
with NovaEngine(0.01, structure=structure,
                algorithm={"type": "gauss_seidel", "order": ["source", "sink"]}) as engine:
    engine.init()
    engine.step()
    engine.terminate()
```

- 固定步长用 `algorithm="fixed_step"`。串行运行可传入 `{"type": "fixed_step", "parallel": False}`。
- Gauss–Seidel 的 `order` 需要按执行顺序列出每个 FMU 实例名，且每个名字只出现一次。
- 强耦合用 `algorithm="strong_coupling"`，参数和端口声明见下节。

选择算法需要使用重新编译的 `libnovac`。原有的默认调用方式也适用于旧版运行库。

## 强耦合的前端接入

强耦合在第一次步进时检查所有已加载 FMU 的实数端口。识别到完整的力源与速度源时，使用这对端口做能量修正与步长自适应。缺少任一角色时，整场仿真使用创建引擎时传入的 `step_size` 和 `parallel` 执行固定步长算法，已有模型连接照常传递。首次步进的日志会记录这一切换。

### 在 FMU 中声明端口

在建模工具中声明下表的变量，并将它们作为实数输入或输出导出到 FMU 的 `modelDescription.xml`。算法按实数变量名识别角色，端口方向由 FMU 声明，端口名区分大小写。每个角色配置一个实例，力与速度的单位及符号约定应配套。例如直线系统使用力和线速度，转动系统使用力矩和角速度。

| FMU 角色 | 实数输出（`causality="output"`） | 实数输入（`causality="input"`） |
| --- | --- | --- |
| 力源 | `F`，广义力 | `V_input`，来自速度源的广义速度 |
| 速度源 | `V`，广义速度 | `F_input`，来自力源的广义力 |

### 在前端选择算法并连接端口

通过模型结构创建引擎时，用 `实例名::端口名` 声明连接。使用 SSP 时，在 `SystemStructure.ssd` 中配置相同的两条实数连接，再把 SSP 路径传给 `NovaEngine`。

```python
from nova_sim_py import NovaEngine, NovaLib, NovaSimulationStructure

with NovaSimulationStructure() as structure:
    structure.add_model("actuator", "actuator.fmu")  # 力源
    structure.add_model("load", "load.fmu")          # 速度源
    structure.make_real_connection("actuator::F", "load::F_input")
    structure.make_real_connection("load::V", "actuator::V_input")

    with NovaEngine(0.0001, structure=structure,
                    algorithm={"type": "strong_coupling", "parallel": False}) as engine:
        if not engine.init():
            raise RuntimeError(NovaLib.get_last_error())
        engine.step()
        engine.terminate()
```

通过 C API 接入时，将 `nova_algorithm_config_t.type` 设为 `NOVA_ALGORITHM_STRONG_COUPLING`。用 `nova_simulation_structure_make_real_connection` 添加连接，再调用 `nova_engine_create_with_algorithm`。SSP 对应的入口是 `nova_engine_create_from_ssp_with_algorithm`。

`step_size` 的单位是秒，须为正有限值。`parallel` 控制退化后的固定步长执行方式，选择强耦合时默认是 `False`。部署时请重新编译并装载对应平台的 `libnovac`。
