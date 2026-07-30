// Socket.IO 연결
const APP_SCRIPT = document.getElementById('ait-trading-script') || document.currentScript;
const APP_BASE_PATH = (window.AIT_BASE_PATH || APP_SCRIPT?.dataset.basePath || '').replace(/\/+$/, '');
function appPath(path) {
    const normalizedPath = path.startsWith('/') ? path : `/${path}`;
    return `${APP_BASE_PATH}${normalizedPath}`;
}
const socket = io({ path: appPath('/socket.io') });
let selectedStockCode = null;
let selectedStock = null;
let currentChartTimeframe = 'D';
let suggestionTimer = null;
const recommendationStocksByCode = new Map();
const heldStocksByCode = new Map();
const heldStockCodes = new Set();
const chartRenderState = {
    candles: [],
    timeframe: 'D',
    hover: null
};
const RECENT_SEARCH_KEY = 'aiTradingRecentStocks';
const TECHNICAL_MODES = ['ichimoku', 'wave'];
const PATTERN_MODES = ['long_surge', 'supply_absorption', 'oversold_pullback'];
const CHART_TIMEFRAME_LABELS = {
    '5': '5분봉',
    '10': '10분봉',
    '30': '30분봉',
    '60': '60분봉',
    D: '일봉',
    W: '주봉',
    M: '월봉'
};

// 섹션 전환
function showSection(sectionId) {
    // 모든 섹션 숨기기
    document.querySelectorAll('.section').forEach(section => {
        section.classList.add('hidden');
    });
    
    // 선택된 섹션 표시
    document.getElementById(sectionId).classList.remove('hidden');

    if (sectionId === 'watched-stocks') {
        loadWatchedStocks();
    }
    if (sectionId === 'held-stocks') {
        loadHeldStocks();
    }
    if (sectionId === 'account') {
        loadAccountBalance();
        loadTradeHistory();
    }
    if (sectionId === 'settings') {
        loadSettings();
    }
}

function getSelectedAnalysisModes() {
    return Array.from(document.querySelectorAll('input[name="analysis-modes"]:checked'))
        .map(input => input.value);
}

function getSelectedModeOperator(selectedModes) {
    const hasPatternMode = selectedModes.some(mode => PATTERN_MODES.includes(mode));
    return hasPatternMode ? 'or' : 'and';
}

function setupAnalysisModeGroups() {
    const technicalInputs = Array.from(document.querySelectorAll('input[data-mode-group="technical"]'));
    const patternInputs = Array.from(document.querySelectorAll('input[data-mode-group="pattern"]'));
    const updateState = changedInput => {
        if (changedInput && changedInput.dataset.modeGroup === 'technical' && changedInput.checked) {
            patternInputs.forEach(input => {
                input.checked = false;
            });
        }

        if (changedInput && changedInput.dataset.modeGroup === 'pattern' && changedInput.checked) {
            technicalInputs.forEach(input => {
                input.checked = false;
            });
        }

        patternInputs.forEach(input => {
            input.disabled = false;
            input.parentElement.classList.remove('opacity-40', 'cursor-not-allowed');
        });
    };

    [...technicalInputs, ...patternInputs].forEach(input => {
        input.addEventListener('change', () => updateState(input));
    });

    updateState();
}

function setupChartTimeframeButtons() {
    document.querySelectorAll('.chart-timeframe-btn').forEach(button => {
        button.addEventListener('click', () => {
            const timeframe = button.dataset.timeframe || 'D';
            if (timeframe === currentChartTimeframe || !selectedStock) {
                updateChartTimeframeButtons(timeframe);
                return;
            }
            currentChartTimeframe = timeframe;
            updateChartTimeframeButtons(timeframe);
            loadStockChart(selectedStock);
        });
    });
    updateChartTimeframeButtons(currentChartTimeframe);
}

function setupChartCrosshairEvents() {
    const canvas = document.getElementById('stock-chart');
    if (!canvas || canvas.dataset.crosshairReady === 'true') return;

    canvas.dataset.crosshairReady = 'true';
    canvas.style.cursor = 'crosshair';
    canvas.addEventListener('mousemove', event => {
        const rect = canvas.getBoundingClientRect();
        chartRenderState.hover = {
            x: event.clientX - rect.left,
            y: event.clientY - rect.top
        };
        renderStockChartCanvas();
    });
    canvas.addEventListener('mouseleave', () => {
        chartRenderState.hover = null;
        renderStockChartCanvas();
    });
    window.addEventListener('resize', () => renderStockChartCanvas());
}

function updateChartTimeframeButtons(activeTimeframe = currentChartTimeframe) {
    document.querySelectorAll('.chart-timeframe-btn').forEach(button => {
        const isActive = button.dataset.timeframe === activeTimeframe;
        button.classList.toggle('bg-blue-600', isActive);
        button.classList.toggle('hover:bg-blue-700', isActive);
        button.classList.toggle('bg-gray-700', !isActive);
        button.classList.toggle('hover:bg-gray-600', !isActive);
    });
}

// 종목 찾기
async function findStocks(options = {}) {
    try {
        const scanLimitInput = document.getElementById('scan-limit');
        const stockList = document.getElementById('stock-list');
        const count = scanLimitInput ? Number(scanLimitInput.value || 10) : 10;
        const selectedModes = options.modes || getSelectedAnalysisModes();
        if (!selectedModes.length) {
            stockList.innerHTML = '<div class="stock-card stock-card-message bg-yellow-900/40 p-4 rounded border border-yellow-700 text-yellow-100">일목, 파동, 장대급등, 장대매물소화, 과매도 중 하나 이상을 선택해 주세요.</div>';
            hideChartPanel();
            return;
        }

        const hasQuery = Boolean(options.query);
        const criteria = {
            query: options.query || '',
            modes: selectedModes,
            mode_operator: options.mode_operator || getSelectedModeOperator(selectedModes),
            scan_limit: options.scan_limit || (hasQuery ? count : 200),
            limit: options.limit || count
        };

        stockList.innerHTML = `<div class="stock-card stock-card-message bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">${hasQuery ? '검색 중...' : '오늘의 테마, 조회상위, 관심종목 후보군에서 검색 중...'}</div>`;
        hideChartPanel();

        const response = await fetch(appPath('/api/find-stocks'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ criteria })
        });
        const payload = await response.json();

        if (!response.ok) {
            throw new Error(payload.error || '검색 요청 실패');
        }

        const stocks = payload;
        renderStockCards(stocks);
    } catch (error) {
        console.error('종목 검색 오류:', error);
        const stockList = document.getElementById('stock-list');
        stockList.innerHTML = `<div class="stock-card stock-card-message bg-red-900/40 p-4 rounded border border-red-700 text-red-100">검색 오류: ${error.message}</div>`;
    }
}

function renderStockCards(stocks) {
    const stockList = document.getElementById('stock-list');
    stockList.innerHTML = '';
    recommendationStocksByCode.clear();

    if (!stocks.length) {
        stockList.innerHTML = '<div class="stock-card stock-card-message bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">조건을 만족하는 종목이 없습니다.</div>';
        return;
    }

    stocks.forEach(stock => {
        const stockCard = document.createElement('div');
        stockCard.className = 'stock-card bg-gray-800 p-3 rounded border border-gray-700 hover:border-blue-500 transition cursor-pointer';
        stockCard.dataset.stockCode = stock.code;
        stockCard.onclick = () => selectStock(stock);
        const checks = stock.checks || {};
        const matchedConditions = [
            checks.ichimoku ? '일목' : '',
            checks.wave ? '파동' : '',
            checks.long_surge ? '장대급등' : '',
            checks.supply_absorption ? '매물소화' : '',
            checks.oversold_pullback ? '과매도' : ''
        ].filter(Boolean);
        const matchedLabels = matchedConditions.join(' ');
        const sourceTags = Array.isArray(stock.source_tags) ? stock.source_tags : [];
        const sourceTagHtml = sourceTags.map(tag => `
            <span class="inline-flex items-center rounded border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-xs text-emerald-100">${tag}</span>
        `).join('');
        const nearMatchTag = stock.near_match ? '<span class="inline-flex items-center rounded border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 text-xs text-amber-100">근접후보</span>' : '';
        recommendationStocksByCode.set(stock.code, { ...stock, matchedConditions, sourceTags });
        const isHeld = heldStockCodes.has(stock.code);
        stockCard.innerHTML = `
            <div class="flex justify-between items-start mb-2">
                <div>
                    <h3 class="text-lg font-bold">${stock.name} (${stock.code})</h3>
                    <p class="text-gray-400">현재가: ${stock.price.toLocaleString()}원</p>
                </div>
                <span class="bg-blue-600 px-2 py-1 rounded text-xs">
                    점수 ${stock.score}
                </span>
            </div>
            ${sourceTagHtml || nearMatchTag ? `<div class="flex flex-wrap gap-1 mb-2">${sourceTagHtml}${nearMatchTag}</div>` : ''}
            <p class="text-sm text-gray-100 mb-3 leading-relaxed">${stock.analysis}</p>
            <div class="grid grid-cols-2 gap-2 text-sm mb-3">
                <div>
                    <p class="text-gray-400 text-xs mb-0.5">테마/실적</p>
                    <p class="font-medium text-gray-100">${stock.theme}</p>
                </div>
                <div>
                    <p class="text-gray-400 text-xs mb-0.5">충족 조건</p>
                    <p class="font-medium text-gray-100">${matchedLabels || '-'}</p>
                </div>
            </div>
            <div class="grid grid-cols-2 gap-2 mb-3">
                <div class="bg-red-100 text-red-950 p-2 rounded border border-red-200">
                    <p class="text-xs text-red-700">매수 목표</p>
                    <p class="font-bold">${stock.buy_point.toLocaleString()}원</p>
                </div>
                <div class="bg-blue-100 text-blue-950 p-2 rounded border border-blue-200">
                    <p class="text-xs text-blue-700">매도 목표</p>
                    <p class="font-bold">${stock.sell_point.toLocaleString()}원</p>
                </div>
            </div>
            <button
                onclick="event.stopPropagation(); addRecommendationWatch('${stock.code}')"
                class="w-full ${isHeld ? 'bg-gray-700 text-gray-400 cursor-not-allowed' : 'bg-red-600 hover:bg-red-700'} px-3 py-2 rounded transition"
                ${isHeld ? 'disabled' : ''}
            >
                ${isHeld ? '보유중' : '매수 감시'}
            </button>
        `;
        stockList.appendChild(stockCard);
    });
    selectStock(stocks[0]);
}

function renderRecommendationPlaceholder() {
    const stockList = document.getElementById('stock-list');
    if (!stockList) return;

    stockList.innerHTML = '<div class="stock-card stock-card-message bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">아직 조회된 추천종목이 없습니다.</div>';
    hideChartPanel();
}

async function searchSelectedStock(stock) {
    addRecentStock(stock);
    renderRecentSearches();
    hideSuggestions();
    showSection('find-stocks');
    await findStocks({ query: stock.code, scan_limit: 1, limit: 1 });
}

async function loadStockSuggestions(query) {
    const suggestionBox = document.getElementById('stock-suggestions');
    if (!suggestionBox) return;

    if (!query.trim()) {
        hideSuggestions();
        return;
    }

    try {
        const response = await fetch(appPath(`/api/stocks?query=${encodeURIComponent(query)}&limit=8`));
        const suggestions = await response.json();
        suggestionBox.innerHTML = '';

        if (!suggestions.length) {
            suggestionBox.innerHTML = '<div class="text-xs text-gray-500 px-2 py-1">추천 종목 없음</div>';
            return;
        }

        suggestions.forEach(stock => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'w-full text-left px-2 py-1.5 rounded bg-gray-900 hover:bg-gray-700 border border-gray-700';
            button.innerHTML = `<span class="font-semibold">${stock.name}</span> <span class="text-gray-400">${stock.code}</span>`;
            button.onclick = () => {
                const input = document.getElementById('sidebar-stock-query');
                if (input) input.value = stock.name;
                searchSelectedStock(stock);
            };
            suggestionBox.appendChild(button);
        });
    } catch (error) {
        suggestionBox.innerHTML = `<div class="text-xs text-red-300 px-2 py-1">${error.message}</div>`;
    }
}

function hideSuggestions() {
    const suggestionBox = document.getElementById('stock-suggestions');
    if (suggestionBox) suggestionBox.innerHTML = '';
}

function addRecentStock(stock) {
    const recents = getRecentStocks().filter(item => item.code !== stock.code);
    recents.unshift({ code: stock.code, name: stock.name });
    localStorage.setItem(RECENT_SEARCH_KEY, JSON.stringify(recents.slice(0, 8)));
}

function getRecentStocks() {
    try {
        return JSON.parse(localStorage.getItem(RECENT_SEARCH_KEY) || '[]');
    } catch {
        return [];
    }
}

function renderRecentSearches() {
    const recentBox = document.getElementById('recent-searches');
    if (!recentBox) return;

    const recents = getRecentStocks();
    recentBox.innerHTML = '';
    if (!recents.length) {
        recentBox.innerHTML = '<span class="text-xs text-gray-600">없음</span>';
        return;
    }

    recents.forEach(stock => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'text-xs px-2 py-1 rounded bg-gray-900 hover:bg-gray-700 border border-gray-700';
        button.textContent = stock.name;
        button.onclick = () => searchSelectedStock(stock);
        recentBox.appendChild(button);
    });
}

function setupSidebarSearch() {
    const input = document.getElementById('sidebar-stock-query');
    if (!input) return;

    input.addEventListener('input', () => {
        clearTimeout(suggestionTimer);
        suggestionTimer = setTimeout(() => loadStockSuggestions(input.value), 180);
    });

    input.addEventListener('keydown', event => {
        if (event.key !== 'Enter') return;
        const firstSuggestion = document.querySelector('#stock-suggestions button');
        if (firstSuggestion) {
            firstSuggestion.click();
        }
    });
}

async function selectStock(stock) {
    selectedStock = stock;
    selectedStockCode = stock.code;
    document.querySelectorAll('.stock-card').forEach(card => {
        card.classList.toggle('active', card.dataset.stockCode === stock.code);
    });

    await loadStockChart(stock);
}

async function loadStockChart(stock) {
    const panel = document.getElementById('chart-panel');
    const title = document.getElementById('chart-title');
    const status = document.getElementById('chart-status');
    panel.classList.remove('hidden');
    title.textContent = `${stock.name} (${stock.code})`;
    updateChartTimeframeButtons(currentChartTimeframe);
    const timeframeLabel = CHART_TIMEFRAME_LABELS[currentChartTimeframe] || '일봉';
    status.textContent = `${timeframeLabel} 차트 데이터 불러오는 중...`;

    try {
        const response = await fetch(appPath(`/api/stock-chart/${stock.code}?timeframe=${encodeURIComponent(currentChartTimeframe)}`));
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || '차트 조회 실패');
        }
        if (!payload.candles || !payload.candles.length) {
            status.textContent = payload.error || `표시할 ${timeframeLabel} 데이터가 없습니다.`;
            clearChart();
            return;
        }
        status.textContent = `${payload.label || timeframeLabel} 캔들 · 일목균형표 · 거래량`;
        drawStockChart(payload.candles, payload.timeframe || currentChartTimeframe);
    } catch (error) {
        status.textContent = `차트 오류: ${error.message}`;
        clearChart();
    }
}

function hideChartPanel() {
    const panel = document.getElementById('chart-panel');
    if (panel) panel.classList.add('hidden');
    selectedStock = null;
    selectedStockCode = null;
    clearChart();
}

function clearChart() {
    const canvas = document.getElementById('stock-chart');
    if (!canvas) return;
    chartRenderState.candles = [];
    chartRenderState.hover = null;
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, canvas.width, canvas.height);
}

function drawStockChart(candles, timeframe = 'D') {
    chartRenderState.candles = candles;
    chartRenderState.timeframe = timeframe;
    renderStockChartCanvas();
}

function renderStockChartCanvas() {
    const canvas = document.getElementById('stock-chart');
    const candles = chartRenderState.candles;
    const timeframe = chartRenderState.timeframe;
    if (!canvas || !candles.length) return;

    const ctx = canvas.getContext('2d');
    const ratio = window.devicePixelRatio || 1;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (!width || !height) return;

    canvas.width = Math.floor(width * ratio);
    canvas.height = Math.floor(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, width, height);

    const padding = { top: 20, right: 54, bottom: 28, left: 58 };
    const volumeHeight = Math.max(86, height * 0.22);
    const priceTop = padding.top;
    const priceBottom = height - padding.bottom - volumeHeight - 18;
    const volumeTop = priceBottom + 24;
    const plotWidth = width - padding.left - padding.right;
    const candleWidth = Math.max(3, Math.min(9, plotWidth / candles.length * 0.62));

    const priceValues = candles.flatMap(item => [
        item.high, item.low, item.conversion, item.base, item.span1, item.span2, item.lagging
    ]).filter(value => value != null && Number.isFinite(value));
    const minPrice = Math.min(...priceValues);
    const maxPrice = Math.max(...priceValues);
    const priceRange = Math.max(1, maxPrice - minPrice);
    const maxVolume = Math.max(...candles.map(item => item.volume || 0), 1);

    const xAt = index => padding.left + (plotWidth * index / Math.max(1, candles.length - 1));
    const yPrice = value => priceBottom - ((value - minPrice) / priceRange) * (priceBottom - priceTop);
    const yVolume = value => height - padding.bottom - (value / maxVolume) * volumeHeight;

    drawGrid(ctx, padding.left, priceTop, width - padding.right, priceBottom);
    drawCloud(ctx, candles, xAt, yPrice);
    drawLine(ctx, candles, 'conversion', xAt, yPrice, '#facc15', 1.2);
    drawLine(ctx, candles, 'base', xAt, yPrice, '#60a5fa', 1.2);
    drawLine(ctx, candles, 'span1', xAt, yPrice, '#34d399', 1);
    drawLine(ctx, candles, 'span2', xAt, yPrice, '#f87171', 1);
    drawLine(ctx, candles, 'lagging', xAt, yPrice, '#c084fc', 1);
    drawCandles(ctx, candles, xAt, yPrice, candleWidth);
    drawVolumes(ctx, candles, xAt, yVolume, height - padding.bottom, candleWidth);
    drawAxes(ctx, candles, minPrice, maxPrice, maxVolume, padding, priceTop, priceBottom, volumeTop, height, width, timeframe);
    drawCrosshair(ctx, {
        candles,
        timeframe,
        hover: chartRenderState.hover,
        padding,
        width,
        height,
        priceTop,
        priceBottom,
        minPrice,
        maxPrice,
        xAt
    });
}

function drawGrid(ctx, left, top, right, bottom) {
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.16)';
    ctx.lineWidth = 1;
    for (let i = 0; i <= 4; i += 1) {
        const y = top + (bottom - top) * i / 4;
        ctx.beginPath();
        ctx.moveTo(left, y);
        ctx.lineTo(right, y);
        ctx.stroke();
    }
}

function drawCloud(ctx, candles, xAt, yPrice) {
    const points = candles
        .map((item, index) => ({ item, x: xAt(index) }))
        .filter(point => point.item.span1 != null && point.item.span2 != null);
    if (points.length < 2) return;

    ctx.beginPath();
    points.forEach((point, index) => {
        const y = yPrice(point.item.span1);
        if (index === 0) ctx.moveTo(point.x, y);
        else ctx.lineTo(point.x, y);
    });
    [...points].reverse().forEach(point => ctx.lineTo(point.x, yPrice(point.item.span2)));
    ctx.closePath();
    ctx.fillStyle = 'rgba(45, 212, 191, 0.12)';
    ctx.fill();
}

function drawLine(ctx, candles, key, xAt, yPrice, color, width) {
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.beginPath();
    let started = false;
    candles.forEach((item, index) => {
        const value = item[key];
        if (value == null) return;
        const x = xAt(index);
        const y = yPrice(value);
        if (!started) {
            ctx.moveTo(x, y);
            started = true;
        } else {
            ctx.lineTo(x, y);
        }
    });
    if (started) ctx.stroke();
}

function drawCandles(ctx, candles, xAt, yPrice, candleWidth) {
    candles.forEach((item, index) => {
        const x = xAt(index);
        const openY = yPrice(item.open);
        const closeY = yPrice(item.close);
        const highY = yPrice(item.high);
        const lowY = yPrice(item.low);
        const rising = item.close >= item.open;
        const color = rising ? '#ef4444' : '#3b82f6';

        ctx.strokeStyle = color;
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.moveTo(x, highY);
        ctx.lineTo(x, lowY);
        ctx.stroke();

        const bodyTop = Math.min(openY, closeY);
        const bodyHeight = Math.max(2, Math.abs(closeY - openY));
        ctx.fillRect(x - candleWidth / 2, bodyTop, candleWidth, bodyHeight);
    });
}

function drawVolumes(ctx, candles, xAt, yVolume, bottom, barWidth) {
    candles.forEach((item, index) => {
        const x = xAt(index);
        const top = yVolume(item.volume || 0);
        ctx.fillStyle = item.close >= item.open ? 'rgba(239, 68, 68, .38)' : 'rgba(59, 130, 246, .38)';
        ctx.fillRect(x - barWidth / 2, top, barWidth, bottom - top);
    });
}

function drawAxes(ctx, candles, minPrice, maxPrice, maxVolume, padding, priceTop, priceBottom, volumeTop, height, width, timeframe = 'D') {
    ctx.fillStyle = '#94a3b8';
    ctx.font = '11px system-ui, -apple-system, BlinkMacSystemFont, sans-serif';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';

    for (let i = 0; i <= 4; i += 1) {
        const value = maxPrice - (maxPrice - minPrice) * i / 4;
        const y = priceTop + (priceBottom - priceTop) * i / 4;
        ctx.fillText(Math.round(value).toLocaleString(), width - 8, y);
    }

    ctx.textAlign = 'left';
    ctx.fillText(`거래량 ${Math.round(maxVolume).toLocaleString()}`, padding.left, volumeTop - 8);

    ctx.textBaseline = 'top';
    const labelIndexes = [0, Math.floor(candles.length / 2), candles.length - 1];
    labelIndexes.forEach(index => {
        const item = candles[index];
        if (!item) return;
        const x = padding.left + (width - padding.left - padding.right) * index / Math.max(1, candles.length - 1);
        ctx.textAlign = index === candles.length - 1 ? 'right' : 'center';
        const label = ['5', '10', '30', '60'].includes(String(timeframe)) ? item.date.slice(11, 16) : item.date.slice(5);
        ctx.fillText(label, x, height - padding.bottom + 8);
    });

    const legend = [
        ['전환', '#facc15'],
        ['기준', '#60a5fa'],
        ['선행1', '#34d399'],
        ['선행2', '#f87171'],
        ['후행', '#c084fc']
    ];
    let legendX = padding.left;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    legend.forEach(([label, color]) => {
        ctx.fillStyle = color;
        ctx.fillRect(legendX, 4, 10, 3);
        ctx.fillStyle = '#cbd5e1';
        ctx.fillText(label, legendX + 14, 0);
        legendX += 58;
    });
}

function drawCrosshair(ctx, options) {
    const {
        candles,
        timeframe,
        hover,
        padding,
        width,
        height,
        priceTop,
        priceBottom,
        minPrice,
        maxPrice,
        xAt
    } = options;
    if (!hover || !candles.length) return;

    const plotLeft = padding.left;
    const plotRight = width - padding.right;
    const chartBottom = height - padding.bottom;
    if (hover.x < plotLeft || hover.x > plotRight || hover.y < priceTop || hover.y > priceBottom) {
        return;
    }

    const plotWidth = plotRight - plotLeft;
    const index = Math.max(0, Math.min(
        candles.length - 1,
        Math.round(((hover.x - plotLeft) / Math.max(1, plotWidth)) * (candles.length - 1))
    ));
    const candle = candles[index];
    const crossX = xAt(index);
    const crossY = hover.y;
    const price = maxPrice - ((crossY - priceTop) / Math.max(1, priceBottom - priceTop)) * (maxPrice - minPrice);

    ctx.save();
    ctx.strokeStyle = 'rgba(226, 232, 240, 0.72)';
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 4]);
    ctx.beginPath();
    ctx.moveTo(plotLeft, crossY);
    ctx.lineTo(plotRight, crossY);
    ctx.moveTo(crossX, priceTop);
    ctx.lineTo(crossX, chartBottom);
    ctx.stroke();
    ctx.setLineDash([]);

    const priceTagRect = drawPriceTag(ctx, formatCurrency(price), crossX, crossY, plotLeft, plotRight, priceTop);
    drawOhlcTooltip(ctx, candle, crossX, crossY, priceTop, plotLeft, plotRight, timeframe, priceTagRect);
    ctx.restore();
}

function drawPriceTag(ctx, label, crossX, crossY, plotLeft, plotRight, topLimit) {
    ctx.font = '12px system-ui, -apple-system, BlinkMacSystemFont, sans-serif';
    ctx.textBaseline = 'middle';
    const textWidth = ctx.measureText(label).width;
    const boxWidth = textWidth + 14;
    const boxHeight = 22;
    let boxX = crossX - boxWidth - 10;
    if (boxX < plotLeft + 4) {
        boxX = crossX + 10;
    }
    boxX = Math.max(plotLeft + 4, Math.min(plotRight - boxWidth - 4, boxX));

    let boxY = crossY - boxHeight - 8;
    if (boxY < topLimit + 4) {
        boxY = crossY + 8;
    }

    fillRoundedRect(ctx, boxX, boxY, boxWidth, boxHeight, 5, 'rgba(15, 23, 42, 0.88)');
    ctx.fillStyle = '#e2e8f0';
    ctx.textAlign = 'left';
    ctx.fillText(label, boxX + 7, boxY + boxHeight / 2);
    return { x: boxX, y: boxY, width: boxWidth, height: boxHeight };
}

function drawOhlcTooltip(ctx, candle, crossX, crossY, topLimit, plotLeft, plotRight, timeframe, priceTagRect = null) {
    if (!candle) return;

    const isMinute = ['5', '10', '30', '60'].includes(String(timeframe));
    const title = isMinute ? candle.date : candle.date.slice(2);
    const lines = [
        title,
        `시가 ${formatCurrency(candle.open)}`,
        `고가 ${formatCurrency(candle.high)}`,
        `저가 ${formatCurrency(candle.low)}`,
        `종가 ${formatCurrency(candle.close)}`
    ];
    ctx.font = '12px system-ui, -apple-system, BlinkMacSystemFont, sans-serif';
    const boxWidth = Math.max(...lines.map(line => ctx.measureText(line).width)) + 18;
    const lineHeight = 18;
    const boxHeight = lines.length * lineHeight + 12;
    let boxX;
    let boxY;
    if (priceTagRect) {
        const priceTagIsLeft = priceTagRect.x < crossX;
        boxX = priceTagIsLeft ? priceTagRect.x : priceTagRect.x + priceTagRect.width - boxWidth;
        boxY = priceTagRect.y - boxHeight - 6;
        if (boxY < topLimit + 4) {
            boxY = priceTagRect.y + priceTagRect.height + 6;
        }
    } else {
        boxX = crossX - boxWidth - 10;
        if (boxX < plotLeft + 4) {
            boxX = crossX + 10;
        }
        boxY = crossY - boxHeight - 10;
        if (boxY < topLimit + 4) {
            boxY = crossY + 10;
        }
    }
    boxX = Math.max(plotLeft + 4, Math.min(boxX, plotRight - boxWidth - 4));
    boxY = Math.max(topLimit + 4, boxY);

    fillRoundedRect(ctx, boxX, boxY, boxWidth, boxHeight, 6, 'rgba(15, 23, 42, 0.78)');
    ctx.strokeStyle = 'rgba(148, 163, 184, 0.38)';
    ctx.strokeRect(boxX + 0.5, boxY + 0.5, boxWidth - 1, boxHeight - 1);

    ctx.textAlign = 'left';
    ctx.textBaseline = 'top';
    lines.forEach((line, index) => {
        ctx.fillStyle = index === 0 ? '#f8fafc' : '#cbd5e1';
        ctx.fillText(line, boxX + 9, boxY + 7 + index * lineHeight);
    });
}

function fillRoundedRect(ctx, x, y, width, height, radius, fillStyle) {
    const safeRadius = Math.min(radius, width / 2, height / 2);
    ctx.fillStyle = fillStyle;
    ctx.beginPath();
    ctx.moveTo(x + safeRadius, y);
    ctx.lineTo(x + width - safeRadius, y);
    ctx.quadraticCurveTo(x + width, y, x + width, y + safeRadius);
    ctx.lineTo(x + width, y + height - safeRadius);
    ctx.quadraticCurveTo(x + width, y + height, x + width - safeRadius, y + height);
    ctx.lineTo(x + safeRadius, y + height);
    ctx.quadraticCurveTo(x, y + height, x, y + height - safeRadius);
    ctx.lineTo(x, y + safeRadius);
    ctx.quadraticCurveTo(x, y, x + safeRadius, y);
    ctx.closePath();
    ctx.fill();
}

function formatCurrency(value) {
    const number = Number(value || 0);
    return `${Math.round(number).toLocaleString()}원`;
}

function formatQuantity(value) {
    const number = Number(value || 0);
    return Number.isInteger(number) ? number.toLocaleString() : number.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function formatRate(value) {
    const number = Number(value || 0);
    const sign = number > 0 ? '+' : '';
    return `${sign}${number.toFixed(2)}%`;
}

function profitColorClass(value) {
    const number = Number(value || 0);
    if (number > 0) return 'text-red-400';
    if (number < 0) return 'text-blue-400';
    return 'text-gray-300';
}

function formatEventTime(value) {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function formatReviewDateTime(value) {
    if (!value) return '-';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '-';
    return date.toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

function formatSignedRate(value) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return '-';
    const number = Number(value);
    return `${number > 0 ? '+' : ''}${number.toFixed(2)}%`;
}

function reviewSideLabel(side) {
    return side === 'sell' ? '매도' : '매수';
}

function reviewOutcomeLabel(outcome) {
    const labels = {
        monitoring: '검증 중',
        buy_underwater: '매수 후 하락',
        buy_rebound_condition_seen: '반등조건 기록',
        sell_too_early_watch: '매도 후 추가상승',
        sell_turn_down_after_high: '상승후 하락전환 기록',
        day_closed: '당일 검증 종료'
    };
    return labels[outcome] || outcome || '검증 중';
}

function reviewTrackingLabel(mode) {
    const labels = {
        baseline: '기본 추적',
        adverse_buy_drop: '매수후 하락 1초수집',
        buy_rebound_condition: '반등조건 관찰',
        adverse_sell_rise: '매도후 상승 1초수집',
        sell_turn_down_after_high: '하락전환 관찰'
    };
    return labels[mode] || mode || '기본 추적';
}

function reviewMetricText(snapshot = {}) {
    const obiPct = snapshot.obi_bid_ratio_pct ?? (snapshot.obi_bid_ratio !== undefined && snapshot.obi_bid_ratio !== null ? Number(snapshot.obi_bid_ratio) * 100 : null);
    const scores = [
        snapshot.ichimoku_score !== null && snapshot.ichimoku_score !== undefined ? `일목 ${Number(snapshot.ichimoku_score).toFixed(1)}` : '',
        snapshot.wave_score !== null && snapshot.wave_score !== undefined ? `파동 ${Number(snapshot.wave_score).toFixed(1)}` : '',
        snapshot.pattern_score !== null && snapshot.pattern_score !== undefined ? `패턴 ${Number(snapshot.pattern_score).toFixed(1)}` : ''
    ].filter(Boolean).join(' · ');
    const source = Array.isArray(snapshot.source_tags) && snapshot.source_tags.length ? ` · ${snapshot.source_tags.join(' ')}` : '';
    const volume = snapshot.volume_growth_rate !== null && snapshot.volume_growth_rate !== undefined ? ` · 거래량 ${Number(snapshot.volume_growth_rate).toFixed(2)}배` : '';
    const rsi = snapshot.rsi14 !== null && snapshot.rsi14 !== undefined ? ` · RSI ${Number(snapshot.rsi14).toFixed(1)}` : '';
    const mfi = snapshot.mfi14 !== null && snapshot.mfi14 !== undefined ? ` · MFI ${Number(snapshot.mfi14).toFixed(1)}` : '';
    const money = snapshot.trading_value_growth_rate !== null && snapshot.trading_value_growth_rate !== undefined ? ` · 거래대금 ${Number(snapshot.trading_value_growth_rate).toFixed(2)}배` : '';
    const profile = snapshot.volume_profile_role ? ` · 매물대 ${snapshot.volume_profile_role}${snapshot.volume_profile_distance_pct !== null && snapshot.volume_profile_distance_pct !== undefined ? ` ${Number(snapshot.volume_profile_distance_pct).toFixed(1)}%` : ''}` : '';
    const investor = snapshot.foreign_institution_double_buy ? ' · 외인기관 양매수' : (
        snapshot.institution_consecutive_buy_days ? ` · 기관 ${snapshot.institution_consecutive_buy_days}일 연속` : ''
    );
    const emergency = snapshot.liquidity_emergency ? ' · 긴급수급' : '';
    const bidCollapse = snapshot.bid_depth_collapse ? ' · 호가공백' : '';
    return `${scores ? `${scores} · ` : ''}순간 ${snapshot.instant_trade_strength ?? '-'} · 당일 ${snapshot.day_trade_strength ?? '-'} · OBI ${obiPct === null || obiPct === undefined ? '-' : `${Number(obiPct).toFixed(1)}%`}${emergency}${bidCollapse}${volume}${money}${rsi}${mfi}${profile}${investor}${source}`;
}

function toggleReviewLogs(containerId) {
    const element = document.getElementById(containerId);
    if (element) element.classList.toggle('hidden');
}

window.toggleReviewLogs = toggleReviewLogs;

function renderTradeReviewLogs(reviews, stockCode, watchType) {
    const containerId = `review-logs-${stockCode}-${watchType}`;
    const count = reviews.length;
    const body = count ? reviews.slice(0, 5).map(review => {
        const sideClass = review.side === 'sell' ? 'text-blue-300' : 'text-red-300';
        const latestEvent = Array.isArray(review.recent_events) && review.recent_events.length ? review.recent_events[0] : null;
        const indexSnapshot = review.index_snapshot?.indices || {};
        const kospi = indexSnapshot.KOSPI;
        const kosdaq = indexSnapshot.KOSDAQ;
        const indexText = [
            kospi?.change_rate !== undefined && kospi?.change_rate !== null ? `KOSPI ${formatSignedRate(kospi.change_rate)}` : '',
            kosdaq?.change_rate !== undefined && kosdaq?.change_rate !== null ? `KOSDAQ ${formatSignedRate(kosdaq.change_rate)}` : ''
        ].filter(Boolean).join(' · ') || '지수 기록 없음';
        const tickRows = Array.isArray(review.recent_ticks) ? review.recent_ticks.slice(0, 4) : [];
        const tickHtml = tickRows.length ? `
            <div class="mt-2 space-y-1">
                ${tickRows.map(tick => `
                    <div class="grid grid-cols-[4.5rem_1fr] gap-2 text-[11px] text-gray-400">
                        <span>${formatEventTime(tick.observed_at)}</span>
                        <span>${reviewTrackingLabel(tick.tracking_mode)} · ${formatCurrency(tick.price)} · ${formatSignedRate(tick.price_change_pct)} · ${reviewMetricText(tick.condition_snapshot || tick)}</span>
                    </div>
                `).join('')}
            </div>
        ` : '';
        return `
            <div class="border border-gray-700 rounded p-3 bg-gray-950/45">
                <div class="flex justify-between gap-2 text-xs">
                    <span class="${sideClass} font-semibold">${reviewSideLabel(review.side)} #${review.idx} · ${reviewOutcomeLabel(review.outcome)}</span>
                    <span class="text-gray-500">${formatReviewDateTime(review.triggered_at)}</span>
                </div>
                <div class="mt-2 grid grid-cols-2 gap-2 text-xs text-gray-300">
                    <span>기준가 ${formatCurrency(review.order_price)}</span>
                    <span>현재변화 ${formatSignedRate(review.side === 'sell' ? review.favorable_pct : review.adverse_pct)}</span>
                    <span>${review.side === 'sell' ? '매도후 고점' : '매수후 저점'} ${formatCurrency(review.side === 'sell' ? review.favorable_price : review.adverse_price)}</span>
                    <span>틱 ${review.tick_count || 0}개</span>
                </div>
                <p class="text-xs text-sky-200 mt-2">${reviewTrackingLabel(review.tracking_mode)}${review.tracking_started_at ? ` · 시작 ${formatReviewDateTime(review.tracking_started_at)}` : ''}</p>
                ${review.turning_point_at ? `<p class="text-xs text-amber-200 mt-1">전환 후보 ${formatCurrency(review.turning_point_price)} · ${formatSignedRate(review.turning_point_pct)} · ${formatReviewDateTime(review.turning_point_at)}</p>` : ''}
                <p class="text-xs text-gray-400 mt-2">${reviewMetricText(review.baseline_snapshot)}</p>
                <p class="text-xs text-gray-500 mt-1">${indexText}</p>
                ${latestEvent ? `<p class="text-xs text-emerald-200 mt-2">${latestEvent.message}</p>` : ''}
                ${tickHtml}
            </div>
        `;
    }).join('') : '<div class="text-xs text-gray-500 border border-gray-700 rounded p-3 bg-gray-950/45">아직 이 종목의 매매 기준 검증 로그가 없습니다.</div>';

    return `
        <div class="mt-3">
            <button type="button" onclick="toggleReviewLogs('${containerId}')" class="bg-gray-800 hover:bg-gray-700 border border-gray-700 rounded px-3 py-2 text-xs transition">
                매매 기준 검증 로그 보기 (${count})
            </button>
            <div id="${containerId}" class="hidden mt-3 space-y-2">
                ${body}
            </div>
        </div>
    `;
}

function watchStatusClass(status) {
    if (status === 'completed') return 'bg-emerald-700 text-emerald-50 border-emerald-500';
    if (status === 'daily_completed') return 'bg-sky-700 text-sky-50 border-sky-500';
    if (status === 'active') return 'bg-green-700 text-green-50 border-green-500';
    return 'bg-amber-700 text-amber-50 border-amber-500';
}

function watchEventClass(status) {
    if (status === 'ordered' || status === 'completed') return 'border-green-700 bg-green-950/35 text-green-100';
    if (status === 'daily_completed') return 'border-sky-700 bg-sky-950/35 text-sky-100';
    if (status === 'failed') return 'border-red-700 bg-red-950/35 text-red-100';
    if (status === 'dry_run') return 'border-amber-700 bg-amber-950/35 text-amber-100';
    return 'border-gray-700 bg-gray-950/35 text-gray-200';
}

function setChecked(id, value) {
    const element = document.getElementById(id);
    if (element) element.checked = Boolean(value);
}

function setValue(id, value) {
    const element = document.getElementById(id);
    if (element) element.value = value ?? '';
}

function getChecked(id) {
    const element = document.getElementById(id);
    return element ? element.checked : false;
}

function getValue(id) {
    const element = document.getElementById(id);
    return element ? element.value : '';
}

function renderSettingsStatus(runtime = {}, settings = {}) {
    const status = document.getElementById('settings-status');
    if (!status) return;

    const modeLabel = {
        observe_only: '검증모드',
        dry_run: '모의주문',
        live: '실거래'
    }[settings.execution_mode] || settings.execution_mode || '-';
    const autoPause = runtime.auto_paused
        ? `<span class="text-red-300">자동정지: ${runtime.pause_reason || '-'}</span>`
        : '<span class="text-emerald-300">자동정지 없음</span>';
    const envText = runtime.env_live_trading_enabled
        ? '<span class="text-emerald-300">실거래 환경변수 ON</span>'
        : '<span class="text-amber-300">실거래 환경변수 OFF</span>';
    const alwaysOn = Array.isArray(runtime.always_on_guards) ? runtime.always_on_guards.join(' · ') : '데이터 신뢰도 체크';

    status.innerHTML = `
        <div class="flex flex-wrap gap-2 mb-2">
            <span class="border border-gray-600 rounded px-2 py-1">현재 모드: ${modeLabel}</span>
            <span class="border border-gray-600 rounded px-2 py-1">${envText}</span>
            <span class="border border-gray-600 rounded px-2 py-1">${autoPause}</span>
            <span class="border border-gray-600 rounded px-2 py-1">연속 실패 ${runtime.consecutive_order_failures || 0}회</span>
        </div>
        <p class="text-xs text-gray-400">항상 적용: ${alwaysOn}</p>
    `;
}

async function loadSettings() {
    const status = document.getElementById('settings-status');
    if (status) status.textContent = '설정을 불러오는 중...';
    try {
        const response = await fetch(appPath('/api/settings'));
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || '설정 조회 실패');
        }
        const settings = payload.settings || {};
        setValue('setting-execution-mode', settings.execution_mode || 'dry_run');
        setChecked('setting-trading-paused', settings.trading_paused);
        setChecked('setting-cooldown-enabled', settings.cooldown_enabled);
        setValue('setting-cooldown-seconds', settings.reorder_cooldown_seconds ?? 60);
        setChecked('setting-price-guard-enabled', settings.price_guard_enabled);
        setValue('setting-buy-drift', settings.max_buy_price_drift_pct ?? 1);
        setValue('setting-sell-drift', settings.max_sell_price_drift_pct ?? 1.5);
        setChecked('setting-loss-kill-enabled', settings.loss_kill_enabled);
        setValue('setting-loss-stop', settings.account_loss_stop_pct ?? 3);
        setChecked('setting-failure-kill-enabled', settings.failure_kill_enabled);
        setValue('setting-max-failures', settings.max_consecutive_order_failures ?? 3);
        setChecked('setting-event-guard-enabled', settings.event_guard_enabled);
        setValue('setting-blocked-codes', Array.isArray(settings.event_blocked_codes) ? settings.event_blocked_codes.join(', ') : '');
        renderSettingsStatus(payload.runtime || {}, settings);
    } catch (error) {
        if (status) {
            status.innerHTML = `<span class="text-red-300">설정 조회 오류: ${error.message}</span>`;
        }
    }
}

async function saveSettings() {
    const settings = {
        execution_mode: getValue('setting-execution-mode'),
        trading_paused: getChecked('setting-trading-paused'),
        cooldown_enabled: getChecked('setting-cooldown-enabled'),
        reorder_cooldown_seconds: Number(getValue('setting-cooldown-seconds') || 60),
        price_guard_enabled: getChecked('setting-price-guard-enabled'),
        max_buy_price_drift_pct: Number(getValue('setting-buy-drift') || 1),
        max_sell_price_drift_pct: Number(getValue('setting-sell-drift') || 1.5),
        loss_kill_enabled: getChecked('setting-loss-kill-enabled'),
        account_loss_stop_pct: Number(getValue('setting-loss-stop') || 3),
        failure_kill_enabled: getChecked('setting-failure-kill-enabled'),
        max_consecutive_order_failures: Number(getValue('setting-max-failures') || 3),
        event_guard_enabled: getChecked('setting-event-guard-enabled'),
        event_blocked_codes: getValue('setting-blocked-codes')
    };

    try {
        const response = await fetch(appPath('/api/settings'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ settings })
        });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || '설정 저장 실패');
        }
        renderSettingsStatus(payload.runtime || {}, payload.settings || {});
        showNotification('운영 설정이 저장되었습니다.');
    } catch (error) {
        showNotification(`설정 저장 오류: ${error.message}`);
    }
}

async function resetAutoPause() {
    try {
        const response = await fetch(appPath('/api/settings/reset-auto-pause'), { method: 'POST' });
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || '자동정지 해제 실패');
        }
        renderSettingsStatus(payload.runtime || {}, payload.settings || {});
        showNotification('자동정지 상태를 해제했습니다.');
    } catch (error) {
        showNotification(`자동정지 해제 오류: ${error.message}`);
    }
}

window.saveSettings = saveSettings;
window.resetAutoPause = resetAutoPause;

// 감시 종목 추가
async function addWatchedStock(stockCode, options = {}) {
    try {
        const response = await fetch(appPath('/api/watched-stocks'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                stock_code: stockCode,
                watch_type: options.watch_type || 'buy',
                name: options.name,
                reason: options.reason,
                source: options.source,
                price: options.price,
                buy_point: options.buy_point,
                sell_point: options.sell_point,
                score: options.score,
                theme: options.theme,
                matched_conditions: options.matched_conditions || [],
                source_tags: options.source_tags || [],
                analysis_scores: options.analysis_scores || {},
                factor_snapshot: options.factor_snapshot || {}
            })
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || '감시 등록 실패');
        }
        showNotification(`${options.name || stockCode} ${options.watch_type === 'sell' ? '매도' : '매수'} 감시에 추가되었습니다.`);
        loadWatchedStocks();
    } catch (error) {
        console.error('감시 종목 추가 오류:', error);
        showNotification(`감시 등록 오류: ${error.message}`);
    }
}

function addRecommendationWatch(stockCode) {
    const stock = recommendationStocksByCode.get(stockCode);
    if (!stock || heldStockCodes.has(stockCode)) return;

    const matchedText = stock.matchedConditions?.length ? stock.matchedConditions.join(', ') : '조건 일부 미충족';
    const reason = [
        `추천종목 선정: ${stock.analysis}`,
        stock.sourceTags?.length ? `후보 출처: ${stock.sourceTags.join(', ')}` : '',
        `충족 조건: ${matchedText}`,
        `테마/실적: ${stock.theme || '-'}`,
        `매수 목표 ${formatCurrency(stock.buy_point)}, 매도 목표 ${formatCurrency(stock.sell_point)}`
    ].filter(Boolean).join(' / ');

    addWatchedStock(stock.code, {
        watch_type: 'buy',
        name: stock.name,
        reason,
        source: 'recommendation',
        price: stock.price,
        buy_point: stock.buy_point,
        sell_point: stock.sell_point,
        score: stock.score,
        theme: stock.theme,
        matched_conditions: stock.matchedConditions || [],
        source_tags: stock.sourceTags || [],
        analysis_scores: stock.analysis_scores || {},
        factor_snapshot: stock.factor_snapshot || {}
    });
}

function addHoldingWatch(stockCode, watchType) {
    const stock = heldStocksByCode.get(stockCode);
    if (!stock) return;

    const isSellWatch = watchType === 'sell';
    const reason = isSellWatch
        ? `보유종목 매도 감시: 보유 ${formatQuantity(stock.quantity)}주, 평균단가 ${formatCurrency(stock.average_price)}, 현재가 ${formatCurrency(stock.current_price)}, 평가손익 ${formatCurrency(stock.profit_loss)} (${formatRate(stock.profit_rate)})`
        : `보유종목 추가 매수 감시: 보유 ${formatQuantity(stock.quantity)}주, 평균단가 ${formatCurrency(stock.average_price)}, 현재가 ${formatCurrency(stock.current_price)}, 평가손익 ${formatCurrency(stock.profit_loss)} (${formatRate(stock.profit_rate)})`;

    addWatchedStock(stock.code, {
        watch_type: watchType,
        name: stock.name || stock.code,
        reason,
        source: 'holding',
        price: stock.current_price,
        sell_point: isSellWatch ? stock.current_price : undefined,
        buy_point: isSellWatch ? undefined : stock.current_price
    });
}

async function removeWatchedStock(stockCode, watchType = 'buy') {
    try {
        const response = await fetch(appPath(`/api/watched-stocks/${encodeURIComponent(stockCode)}/${encodeURIComponent(watchType)}`), {
            method: 'DELETE'
        });
        const data = await response.json();
        if (!response.ok) {
            throw new Error(data.error || '감시 제거 실패');
        }
        showNotification(`${stockCode} 감시가 제거되었습니다.`);
        loadWatchedStocks();
    } catch (error) {
        console.error('감시 종목 제거 오류:', error);
        showNotification(`감시 제거 오류: ${error.message}`);
    }
}

// 감시 종목 로드
async function loadWatchedStocks() {
    try {
        const response = await fetch(appPath('/api/watched-stocks'));
        const stocks = await response.json();
        if (!response.ok) {
            throw new Error(stocks.error || '감시종목 조회 실패');
        }

        let reviewLogs = [];
        try {
            const reviewResponse = await fetch(appPath('/api/trade-reviews?limit=120'));
            if (reviewResponse.ok) {
                reviewLogs = await reviewResponse.json();
            }
        } catch (reviewError) {
            console.warn('매매 기준 검증 로그 조회 오류:', reviewError);
        }
        const reviewsByStock = new Map();
        reviewLogs.forEach(review => {
            const list = reviewsByStock.get(review.stock_code) || [];
            list.push(review);
            reviewsByStock.set(review.stock_code, list);
        });
        
        const watchedList = document.getElementById('watched-list');
        watchedList.innerHTML = '';

        if (!stocks.length) {
            watchedList.innerHTML = '<div class="bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">감시 중인 종목이 없습니다.</div>';
            return;
        }
        
        stocks.forEach(item => {
            const stockCode = item.stock_code || item.code || item;
            const stockName = item.name || stockCode;
            const watchType = item.watch_type || 'buy';
            const isSellWatch = watchType === 'sell';
            const badgeClass = isSellWatch ? 'bg-blue-600' : 'bg-red-600';
            const badgeLabel = isSellWatch ? '매도 감시' : '매수 감시';
            const conditions = item.matched_conditions?.length ? item.matched_conditions.join(', ') : '-';
            const statusClass = watchStatusClass(item.watch_status);
            const statusLabel = item.watch_status_label || (isSellWatch ? '매도 감시 예약' : '매수 감시 예약');
            const progress = Number(item.order_progress_pct || 0);
            const progressWidth = Math.min(100, Math.max(0, progress));
            const nextAllocationText = item.next_allocation_pct ? `다음 ${item.next_allocation_pct}%` : '추가 주문 없음';
            const progressHtml = !isSellWatch ? `
                <div class="mt-3">
                    <div class="flex justify-between text-xs text-gray-300 mb-1">
                        <span>분할 주문 진행</span>
                        <span>${progress}% · ${nextAllocationText}</span>
                    </div>
                    <div class="h-2 rounded bg-gray-700 overflow-hidden">
                        <div class="h-full bg-red-500" style="width: ${progressWidth}%"></div>
                    </div>
                </div>
            ` : '';
            const events = Array.isArray(item.watch_events) ? item.watch_events.slice(0, 4) : [];
            const eventsHtml = events.length ? `
                <div class="mt-3 space-y-2">
                    ${events.map(event => `
                        <div class="border ${watchEventClass(event.status)} rounded px-3 py-2 text-xs">
                            <div class="flex justify-between gap-2">
                                <span>${event.message || '-'}</span>
                                <span class="text-gray-400 shrink-0">${formatEventTime(event.timestamp)}</span>
                            </div>
                        </div>
                    `).join('')}
                </div>
            ` : '';
            const reviewLogsHtml = renderTradeReviewLogs(reviewsByStock.get(stockCode) || [], stockCode, watchType);
            const stockCard = document.createElement('div');
            stockCard.className = 'bg-gray-800 p-4 rounded border border-gray-700';
            stockCard.innerHTML = `
                <div class="flex justify-between items-start gap-4">
                    <div>
                        <div class="flex items-center gap-2 flex-wrap">
                            <h3 class="text-lg font-bold">${stockName} <span class="text-gray-400">(${stockCode})</span></h3>
                            <span class="${badgeClass} px-2 py-1 rounded text-xs">${badgeLabel}</span>
                            <span class="${statusClass} border px-2 py-1 rounded text-xs">${statusLabel}</span>
                        </div>
                        <p class="text-gray-400 mt-1">출처 ${item.source || 'manual'}</p>
                    </div>
                    <button onclick="removeWatchedStock('${stockCode}', '${watchType}')" class="bg-gray-700 hover:bg-gray-600 px-4 py-2 rounded transition">
                        제거
                    </button>
                </div>
                ${progressHtml}
                <div class="mt-4 bg-gray-900/70 border border-gray-700 rounded p-3">
                    <p class="text-gray-400 text-xs mb-1">${isSellWatch ? '매도 감시 이유' : '매수 감시 이유'}</p>
                    <p class="text-sm text-gray-100 leading-relaxed">${item.reason || '감시 등록 사유 없음'}</p>
                    <p class="text-xs text-gray-500 mt-2">충족 조건: ${conditions}</p>
                    ${eventsHtml}
                    ${reviewLogsHtml}
                </div>
            `;
            watchedList.appendChild(stockCard);
        });
    } catch (error) {
        console.error('감시 종목 로드 오류:', error);
        const watchedList = document.getElementById('watched-list');
        if (watchedList) {
            watchedList.innerHTML = `<div class="bg-red-900/40 p-4 rounded border border-red-700 text-red-100">감시종목 조회 오류: ${error.message}</div>`;
        }
    }
}

// 보유 종목 로드
async function loadHeldStocks() {
    const heldList = document.getElementById('held-list');
    if (!heldList) return;

    try {
        heldList.innerHTML = '<div class="bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">보유종목 불러오는 중...</div>';
        const response = await fetch(appPath('/api/held-stocks'));
        const payload = await response.json();
        if (!response.ok) {
            throw new Error(payload.error || '보유종목 조회 실패');
        }

        heldList.innerHTML = '';
        heldStocksByCode.clear();
        heldStockCodes.clear();
        if (!payload.length) {
            heldList.innerHTML = '<div class="bg-gray-800 p-4 rounded border border-gray-700 text-gray-300">현재 보유종목이 없습니다.</div>';
            return;
        }

        payload.forEach(stock => {
            heldStocksByCode.set(stock.code, stock);
            heldStockCodes.add(stock.code);
            const profitClass = profitColorClass(stock.profit_loss);
            const stockCard = document.createElement('div');
            stockCard.className = 'bg-gray-800 p-4 rounded border border-gray-700';
            stockCard.innerHTML = `
                <div class="flex justify-between items-start gap-4">
                    <div>
                        <h3 class="text-lg font-bold">${stock.name || stock.code} <span class="text-gray-400">(${stock.code})</span></h3>
                        <p class="text-gray-400 mt-1">보유 ${formatQuantity(stock.quantity)}주 · 주문가능 ${formatQuantity(stock.available_quantity)}주</p>
                    </div>
                    <div class="text-right">
                        <p class="text-gray-400 text-xs">평가손익</p>
                        <p class="font-bold ${profitClass}">${formatCurrency(stock.profit_loss)} (${formatRate(stock.profit_rate)})</p>
                    </div>
                </div>
                <div class="grid grid-cols-2 md:grid-cols-4 gap-3 mt-4 text-sm">
                    <div>
                        <p class="text-gray-400">평균단가</p>
                        <p class="font-semibold">${formatCurrency(stock.average_price)}</p>
                    </div>
                    <div>
                        <p class="text-gray-400">현재가</p>
                        <p class="font-semibold">${formatCurrency(stock.current_price)}</p>
                    </div>
                    <div>
                        <p class="text-gray-400">매입금액</p>
                        <p class="font-semibold">${formatCurrency(stock.purchase_amount)}</p>
                    </div>
                    <div>
                        <p class="text-gray-400">평가금액</p>
                        <p class="font-semibold">${formatCurrency(stock.evaluation_amount)}</p>
                    </div>
                </div>
                <div class="grid grid-cols-2 gap-2 mt-4">
                    <button onclick="addHoldingWatch('${stock.code}', 'sell')" class="bg-blue-600 hover:bg-blue-700 px-3 py-2 rounded transition">
                        매도 감시
                    </button>
                    <button onclick="addHoldingWatch('${stock.code}', 'buy')" class="bg-red-600 hover:bg-red-700 px-3 py-2 rounded transition">
                        매수 감시
                    </button>
                </div>
            `;
            heldList.appendChild(stockCard);
        });
    } catch (error) {
        console.error('보유 종목 로드 오류:', error);
        heldList.innerHTML = `<div class="bg-red-900/40 p-4 rounded border border-red-700 text-red-100">보유종목 조회 오류: ${error.message}</div>`;
    }
}

// 계좌 잔고 로드
async function loadAccountBalance() {
    try {
        const response = await fetch(appPath('/api/account-balance'));
        const account = await response.json();
        if (!response.ok) {
            throw new Error(account.error || '잔고 조회 실패');
        }

        const profitClass = profitColorClass(account.profit_loss);
        const totalBalance = document.getElementById('total-balance');
        const profitLoss = document.getElementById('profit-loss');
        const profitRate = document.getElementById('profit-rate');

        if (totalBalance) totalBalance.textContent = formatCurrency(account.balance);
        if (profitLoss) {
            profitLoss.textContent = formatCurrency(account.profit_loss);
            profitLoss.className = `text-2xl font-bold ${profitClass}`;
        }
        if (profitRate) {
            profitRate.textContent = formatRate(account.profit_rate);
            profitRate.className = `text-2xl font-bold ${profitClass}`;
        }
    } catch (error) {
        console.error('잔고 조회 오류:', error);
        showNotification(`잔고 조회 오류: ${error.message}`);
    }
}

// 거래 내역 로드
async function loadTradeHistory() {
    try {
        const response = await fetch(appPath('/api/trade-history'));
        const trades = await response.json();
        
        const table = document.getElementById('trade-history-table');
        table.innerHTML = '';
        
        trades.forEach(trade => {
            const row = document.createElement('tr');
            row.className = 'border-t border-gray-700 hover:bg-gray-700 transition';
            row.innerHTML = `
                <td class="px-4 py-2">${new Date(trade.timestamp).toLocaleTimeString()}</td>
                <td class="px-4 py-2">${trade.stock}</td>
                <td class="px-4 py-2">
                    <span class="bg-${trade.type === 'buy' ? 'green' : 'red'}-600 px-2 py-1 rounded text-sm">
                        ${trade.type === 'buy' ? '매수' : '매도'}
                    </span>
                </td>
                <td class="px-4 py-2 text-right">${trade.quantity}</td>
                <td class="px-4 py-2 text-right">${trade.price.toLocaleString()}원</td>
                <td class="px-4 py-2 text-right">${(trade.quantity * trade.price).toLocaleString()}원</td>
            `;
            table.appendChild(row);
        });
    } catch (error) {
        console.error('거래 내역 로드 오류:', error);
    }
}

// 알림 표시
function showNotification(message) {
    const notification = document.getElementById('notification');
    notification.textContent = message;
    notification.classList.remove('hidden');
    
    setTimeout(() => {
        notification.classList.add('hidden');
    }, 3000);
}

// Socket.IO 이벤트 리스너
socket.on('trade_signal', (data) => {
    showNotification(`[${data.signal.toUpperCase()}] ${data.stock} @ ${data.price.toLocaleString()}원`);
    loadTradeHistory();
    loadWatchedStocks();
});

socket.on('realtime_data', (data) => {
    console.log('실시간 데이터:', data);
});

// 페이지 로드 시 초기화
document.addEventListener('DOMContentLoaded', () => {
    setupAnalysisModeGroups();
    setupChartTimeframeButtons();
    setupChartCrosshairEvents();
    setupSidebarSearch();
    renderRecentSearches();
    renderRecommendationPlaceholder();
    loadWatchedStocks();
    loadHeldStocks();
    loadAccountBalance();
    loadTradeHistory();
    setInterval(loadWatchedStocks, 5000);
});
