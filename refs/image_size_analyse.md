# Image节点RenderedImageInfo与FrameRect尺寸分析报告

## 一、背景与目标

### 1.1 背景
在鸿蒙应用开发中，Image组件加载的图片原始尺寸（RenderedImageInfo中的Width和Height）可能与实际显示尺寸（FrameRect）存在较大差异。当RenderedImageInfo尺寸远大于FrameRect时，会导致不必要的内存占用，影响应用性能。

### 1.2 分析目标
- 解析Image节点的`RenderedImageInfo`属性
- 统计`RenderedImageInfo尺寸 > FrameRect size`的Image节点
- 评估超出部分的内存占用值
- 识别内存占用较大的Image节点，为优化提供数据支持

## 二、实现方案

### 2.1 技术架构

```shell
# 执行hidumper命令获取Focus window信息, 查找 "Focus window: " 后面的数字
hidumper -s WindowManagerService -a '-a'

# 执行hidumper dump命令
hidumper -s WindowManagerService -a '-w {window_id} -default'
```
**示例：Image节点dump信息**

```text
Image childSize:0
    ID: 677
    Depth: 52
    InstanceId: 100000
    AccessibilityId: 680
    ShouldRerender: 1
    FrameRect: RectT (0.00, 0.00) - [515.00 x 386.25]
    PaintRect without transform: RectT (0.00, 0.00) - [515.00 x 386.00]
    ParentLayoutConstraint: minSize: [[0.00 x 0.00]]maxSize: [[515.00 x 386.25]]percentReference: [[515.00 x 386.25]]parentIdealSize: [[515.00 x 386.25]]selfIdealSize: [[NA x NA]]
    top: 466.000000 left: 18.000000
    BorderRadius: radiusTopLeft: [0.00px]radiusTopRight: [0.00px]radiusBottomLeft: [0.00px]radiusBottomRight: [0.00px]
    User defined constraint: minSize: [NA]maxSize: [NA]selfIdealSize: [[100.00% x 100.00%]]
    ContentConstraint: minSize: [[0.00 x 0.00]]maxSize: [[515.00 x 386.25]]percentReference: [[515.00 x 386.25]]parentIdealSize: [[515.00 x 386.25]]selfIdealSize: [[515.00 x 386.25]]
    zIndex: 0
    WidthLayoutPolicy: NA HeightLayoutPolicy: NA
    ------------start print dragInfo
    Draggable: false UserSet: true CustomerSet: true
    DragPreview: Has customNode: NO Has pixelMap: NO extraInfo:  inspectorId: 
    Event: OnDragStart: NO OnDragEnter: NO OnDragLeave: NO OnDragMove: NO OnDrop: NO OnDragEnd: NO
    DefaultOnDragStart: NO CustomerOnDragEnter: NO CustomerOnDragLeave: NO CustomerOnDragMove: NO CustomerOnDrop: NO CustomerOnDragEnd: NO
    ------------end print dragInfo
    
    ---- Image Component Layout Dump ----
    url: pixmapID: 0x5d2ec89200 -> modifyID: details: _w720_h540_rowStride2880_byteCount1555200
    SrcType: 10
    AbilityName: 0
    BundleName: 
    ModuleName: 
    ColorMode: 0
    LocalColorMode: 2
    altUrl: empty source
    objectFit: COVER
    fitOriginalSize: false
    autoResize:false
    ---- Image Component Render Dump ----
    renderMode: Original
    objectRepeat: NO_REPEAT
    colorFilter: [1.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 1.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 1.000000, 0.000000, 0.000000, 0.000000, 0.000000, 0.000000, 1.000000, 0.000000]
    matchTextDirection:false
    needBorderRadius:true
    ImageBorderRadius:radiusTopLeft: [0.00px]radiusTopRight: [0.00px]radiusBottomLeft: [0.00px]radiusBottomRight: [0.00px]
    borderRadius:radiusTopLeft: [0.00px]radiusTopRight: [0.00px]radiusBottomLeft: [0.00px]radiusBottomRight: [0.00px]
    resizableSlice: Slice is null
    resizableLattice:Lattice is null
    ---- SVG Related Dump ----
    Your SVG related log description here
    ---- Image Component (Excluding Layout and Drawing) Other Info Dump ----
    RenderedImageInfo: {RenderStatus: Success, Width: 720, Height: 540, Row Stride: 2880, Row Bytes: 2880, Byte Count: 1555200, Is HDR: false, Alpha Type: 2, Pixel Format: 3, Allocator Type: 2, Pixel Map ID: 0x5d2ec89200 }
    syncLoad:false
    currentLoadImageState : LOAD_SUCCESS
    rawImageSize: [720.00 x 540.00]
    LoadErrorMsg: 
    ImageDataSizeInfo: [fileSize=0, dataSize=0]
    draggable:false
    userOrientation: UP
    selfOrientation: UP
    enableAnalyzer: false
    ------------start print rsNode
    CanvasNode[145620866171280] child[] token:145620866170881 modifierExtractor rsUIContext token is 145620866170881node Is 1 Bounds[0.0 0.0 515.0 386.0] Frame[0.0 0.0 515.0 386.0]
```

**处理流程**

```text
element_tree.txt (hidumper导出)
    ↓
ArkUITreeParser (解析组件树)
    ↓
Image节点识别与属性提取
    ↓
RenderedImageInfo vs FrameRect 对比分析
    ↓
内存占用计算与统计
    ↓
JSON报告生成
```

### 2.2 核心实现

#### 2.2.1 解析器增强
在 `arkui_tree_parser.py` 中新增 `RenderedImageInfo` 属性解析功能：

```python
def _parse_renderedimageinfo_to_size(self, renderedimageinfo_value: str) -> Optional[tuple[int, int]]:
    """解析RenderedImageInfo属性值为尺寸元组
    格式: {RenderStatus: Success, Width: 720, Height: 540, ...}
    从RenderedImageInfo中提取Width和Height
    """
    # 使用正则表达式提取Width和Height
    width_pattern = r'Width:\s*(\d+)'
    height_pattern = r'Height:\s*(\d+)'
    width_match = re.search(width_pattern, renderedimageinfo_value)
    height_match = re.search(height_pattern, renderedimageinfo_value)
    if width_match and height_match:
        width = int(width_match.group(1))
        height = int(height_match.group(1))
        return width, height
    return None
```

#### 2.2.2 分析脚本
创建 `image_size_analyzer.py` 实现以下功能：

1. **组件树遍历**：递归遍历所有Image组件节点
2. **尺寸对比**：比较RenderedImageInfo与FrameRect尺寸
3. **内存计算**：基于RGBA格式（每像素4字节）计算内存占用
4. **数据过滤**：仅统计超出内存大于0.1MB的Image节点
5. **结果排序**：按超出内存大小降序排列

### 2.3 内存占用计算公式

```text
RenderedImageInfo内存 = RenderedImageInfo.Width × RenderedImageInfo.Height × 4 字节
FrameRect内存 = FrameRect.width × FrameRect.height × 4 字节
超出内存 = RenderedImageInfo内存 - FrameRect内存
```

## 三、分析结果

### 3.1 总体统计

| 指标 | 数值 |
|------|------|
| 总Image节点数 | 62 |
| 包含RenderedImageInfo的Image节点数 | 62 |
| RenderedImageInfo尺寸 > FrameRect的Image节点数（过滤前） | 37 |
| **超出内存 > 0.1MB的Image节点数（过滤后）** | **16** |
| **总超出内存** | **18.58 MB** |
| 总FrameRect面积 | 5,266,037 像素² |
| 总RenderedImageInfo面积 | 7,939,181 像素² |

### 3.2 Top 5 内存占用最大的Image节点

| 排名 | ID | FrameRect | RenderedImageInfo | 超出内存 | 超出比例 |
|------|-----|-----------|-------------------|----------|----------|
| 1 | 3157 | 66×66 | 540×960 | **1.96 MB** | 119.01x |
| 2 | 2815 | 359×479 | 540×960 | **1.32 MB** | 3.01x |
| 3 | 2843 | 359×479 | 540×960 | **1.32 MB** | 3.01x |
| 4 | 2871 | 359×479 | 540×960 | **1.32 MB** | 3.01x |
| 5 | 2899 | 359×479 | 540×960 | **1.32 MB** | 3.01x |

### 3.3 内存占用分布

- **最大超出内存**：1.96 MB（ID: 3157）
- **最小超出内存**：0.16 MB（ID: 3938, 3939）
- **平均超出内存**：1.16 MB
- **超出内存中位数**：1.32 MB

### 3.4 典型问题案例

#### 案例1：极端超出（ID: 3157）
- **FrameRect**: 66×66 像素（面积：4,356）
- **RenderedImageInfo**: 540×960 像素（面积：518,400）
- **超出比例**: 119.01倍
- **超出内存**: 1.96 MB
- **问题分析**: 一个540×960的大图被压缩到66×66显示，内存浪费严重

#### 案例2：批量问题（ID: 2815-3095等）
- **FrameRect**: 359×479 像素
- **RenderedImageInfo**: 540×960 像素
- **超出内存**: 1.32 MB/个
- **问题分析**: 多个相同尺寸的图片都存在超出问题，累计内存占用较大

## 四、主要发现

### 4.1 内存浪费情况
1. **16个Image节点**存在明显的内存浪费，总超出内存达**18.58 MB**
2. **最严重案例**：超出比例达到119倍，单个节点浪费内存1.96 MB
3. **批量问题**：12个Image节点使用相同的540×960图片，但显示尺寸仅为359×479

### 4.2 问题模式
1. **大图小显**：原始图片尺寸远大于显示尺寸
2. **重复问题**：相同尺寸的图片在多处使用，都存在超出问题
3. **隐藏节点**：部分Image节点的FrameRect为0×0，但仍加载了完整图片

### 4.3 影响评估
- **内存占用**：18.58 MB的额外内存占用
- **性能影响**：大尺寸图片的加载和渲染会消耗更多CPU和GPU资源
- **用户体验**：可能导致应用卡顿、内存不足等问题

## 五、优化建议

### 5.1 图片预缩放
- 在加载图片前，根据实际显示尺寸进行预缩放
- 使用图片加载库的缩放功能，避免加载过大图片

### 5.2 多尺寸图片资源
- 为不同显示场景准备不同尺寸的图片资源
- 使用@2x、@3x等资源适配不同屏幕密度

### 5.3 图片懒加载与缓存优化
- 对列表中的图片实现懒加载
- 合理设置图片缓存策略，避免重复加载

### 5.4 代码层面优化
- 检查Image组件的objectFit属性设置
- 确保图片尺寸与显示尺寸匹配
- 对隐藏节点（FrameRect为0）的图片延迟加载

## 六、技术实现细节

### 6.1 文件结构

```text
https://gitcode.com/SMAT/ArkAnalyzer-HapRay/tree/main/
perf_testing/hapray/ui_detector/
├── arkui_tree_parser.py      # 组件树解析器（已增强RenderedImageInfo解析）
└── image_size_analyzer.py     # Image尺寸分析脚本
perf_testing/hapray/core/
└── capture_ui.py  # 导出组件树
```

### 6.2 使用方法

```bash
# 分析element_tree文件
python -m hapray.ui_detector.image_size_analyzer \
    <element_tree_file> \
    <output_json_file>

# 示例
python -m hapray.ui_detector.image_size_analyzer \
    reports/20251201152952/PerformanceDynamic_Manual/ui/step1/element_tree_start_1.txt \
    reports/20251201152952/PerformanceDynamic_Manual/ui/step1/image_size_analysis.json
```

### 6.3 输出格式
分析结果以JSON格式保存，包含：
- `total_images`: 总Image节点数
- `images_with_renderedimageinfo`: 包含RenderedImageInfo的Image节点数
- `images_exceeding_framerect`: 超出FrameRect的Image节点列表（按超出内存降序）
- `total_excess_memory_bytes`: 总超出内存（字节）
- `total_excess_memory_mb`: 总超出内存（MB）
- `statistics`: 统计信息（最大超出比例、最大超出Image等）

## 七、总结

本次分析成功识别了16个存在明显内存浪费的Image节点，总超出内存达18.58 MB。通过对比RenderedImageInfo和FrameRect尺寸，我们发现：

1. **问题普遍存在**：62个Image节点中有37个存在超出问题（过滤后16个超过0.1MB阈值）
2. **内存浪费严重**：单个节点最大浪费1.96 MB，累计浪费18.58 MB
3. **优化空间大**：通过图片预缩放、多尺寸资源等优化手段，可显著降低内存占用

建议优先处理超出内存大于1MB的Image节点，特别是ID为3157的极端案例和12个使用540×960图片的批量问题节点。

---

**报告生成时间**: 2025-01-09  
**分析工具版本**: image_size_analyzer v1.0  
**数据来源**: element_tree_start_1.txt

