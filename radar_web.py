# -*- coding: utf-8 -*-
"""
Radar Estatístico B3 - Backend Completo
100% Trade Certo (Ricardo Brasil)
Rating Móvel, Fórmulas Independentes, 8 Colunas, Parar/Reativar, Volume Eliminatório
"""

from flask import Flask, jsonify, request, send_from_directory
from flask_cors import CORS
import yfinance as yf
import requests
import numpy as np
import pandas as pd
from datetime import datetime, timedelta
import threading
import time
import json
import os
import logging
import math

app = Flask(__name__, static_folder='.', static_url_path='')
CORS(app)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============================================================
# CONFIGURAÇÃO GLOBAL
# ============================================================
CONFIG = {
    'BRAPI_TOKEN': '',
    'ATIVOS': ['PETR4', 'VALE3', 'ITUB4', 'BBDC4', 'ABEV3',
               'BBAS3', 'WEGE3', 'RENT3', 'SUZB3', 'EQTL3'],
    'INTERVALO_MONITOR': 60,
    'HORARIO_ABERTURA': 10,
    'HORARIO_FECHAMENTO': 18,
    'ANOS_HISTORICO': 5,
    'TAXA_ACERTO_MINIMA': 75,
    'OCORRENCIAS_MINIMAS': 20,
    'FILTRO_80_20': True
}

# ============================================================
# CONFIGURAÇÃO DA ESTRATÉGIA (Trade Certo)
# ============================================================
ESTRATEGIA_PADRAO = {
    'data_inicio': '',
    'data_fim': '',
    'direcao': 'ambos',
    'pct_ganho': '',
    'pct_loss': '',
    'tipo_estrategia': 'todos',
    'hora_inicial': '',
    'hora_final': '',
    'variacao_pct': '',
    'acerto_minimo': 75,
    'ocorrencias_minimo': 20,
    'ganho_medio_minimo': 0.10,
    'rating_movel_minimo': 75,
    'rating_movel_janela_eventos': 20,
    'rating_movel_janela_dias': 60,
    'pct_max_volume': 2.0,
    'volume_minimo_diario': 100000,
    'volume_medio_minimo_selecao': 500000
}

ESTRATEGIA_CONFIG = {}

# ============================================================
# ESTADO GLOBAL
# ============================================================
estado = {
    'monitorando': False,
    'thread_monitor': None,
    'resultados': {},
    'sinais_ativos': [],
    'historico_sinais': [],
    'logs': [],
    'ultima_atualizacao': None,
    'gestao_risco': {
        'capital': 5000,
        'risco_por_operacao': 2.0,
        'max_operacoes_dia': 3,
        'max_exposicao': 30
    },
    'rating_status': {}
}

# ============================================================
# FUNÇÕES AUXILIARES
# ============================================================

def log(msg, tipo='info'):
    entrada = {
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'tipo': tipo,
        'mensagem': msg
    }
    estado['logs'].append(entrada)
    if len(estado['logs']) > 500:
        estado['logs'] = estado['logs'][-500:]
    if tipo == 'erro':
        logger.error(msg)
    else:
        logger.info(msg)


def carregar_estrategia():
    global ESTRATEGIA_CONFIG
    try:
        if os.path.exists('estrategia_config.json'):
            with open('estrategia_config.json', 'r') as f:
                ESTRATEGIA_CONFIG = json.load(f)
                log('Estratégia carregada do arquivo')
        else:
            ESTRATEGIA_CONFIG = ESTRATEGIA_PADRAO.copy()
    except Exception as e:
        log(f'Erro ao carregar estratégia: {e}', 'erro')
        ESTRATEGIA_CONFIG = ESTRATEGIA_PADRAO.copy()


def salvar_estrategia(config):
    global ESTRATEGIA_CONFIG
    ESTRATEGIA_CONFIG = config
    try:
        with open('estrategia_config.json', 'w') as f:
            json.dump(config, f, indent=2)
        log('Estratégia salva com sucesso')
    except Exception as e:
        log(f'Erro ao salvar estratégia: {e}', 'erro')


def obter_parametros_estrategia():
    params = ESTRATEGIA_PADRAO.copy()
    for k, v in ESTRATEGIA_CONFIG.items():
        if v != '' and v is not None:
            params[k] = v
    return params


def carregar_rating_status():
    try:
        if os.path.exists('rating_status.json'):
            with open('rating_status.json', 'r') as f:
                estado['rating_status'] = json.load(f)
                log('Rating status carregado')
    except Exception as e:
        log(f'Erro ao carregar rating status: {e}', 'erro')


def salvar_rating_status():
    try:
        with open('rating_status.json', 'w') as f:
            json.dump(estado['rating_status'], f, indent=2)
    except Exception as e:
        log(f'Erro ao salvar rating status: {e}', 'erro')


def obter_chave_formula(ticker, formula_nome, faixa):
    return f"{ticker}|{formula_nome}|{faixa}"


def verificar_rating_ativo(ticker, formula_nome, faixa):
    chave = obter_chave_formula(ticker, formula_nome, faixa)
    if chave in estado['rating_status']:
        info = estado['rating_status'][chave]
        return info.get('ativo', True), info
    return True, {}


def atualizar_rating_status(ticker, formula_nome, faixa, rating_atual, limiar):
    """
    Atualiza status: pausa se rating < limiar, reativa se rating >= limiar.
    Retorna: (ativo: bool, acao: str)
    """
    chave = obter_chave_formula(ticker, formula_nome, faixa)
    agora = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    status_anterior = estado['rating_status'].get(chave, {})
    estava_ativo = status_anterior.get('ativo', True)

    if rating_atual < limiar:
        estado['rating_status'][chave] = {
            'ativo': False,
            'rating_atual': rating_atual,
            'limiar': limiar,
            'pausado_em': status_anterior.get('pausado_em', agora),
            'reativado_em': None,
            'ultima_verificacao': agora
        }
        salvar_rating_status()
        if estava_ativo:
            log(f'⛔ PAUSADO: {ticker} | {formula_nome} | {faixa} | Rating: {rating_atual}% < {limiar}%')
            return False, 'pausado'
        return False, 'mantido_pausado'
    else:
        estado['rating_status'][chave] = {
            'ativo': True,
            'rating_atual': rating_atual,
            'limiar': limiar,
            'pausado_em': None,
            'reativado_em': agora if not estava_ativo else status_anterior.get('reativado_em'),
            'ultima_verificacao': agora
        }
        salvar_rating_status()
        if not estava_ativo:
            log(f'✅ REATIVADO: {ticker} | {formula_nome} | {faixa} | Rating: {rating_atual}% >= {limiar}%')
            return True, 'reativado'
        return True, 'mantido_ativo'


def remover_outliers(valores):
    """Remove outliers usando 2 desvios-padrão."""
    if len(valores) < 5:
        return valores, 0
    arr = np.array(valores)
    media = np.mean(arr)
    desvio = np.std(arr)
    if desvio == 0:
        return valores, 0
    limite_inf = media - 2 * desvio
    limite_sup = media + 2 * desvio
    limpos = arr[(arr >= limite_inf) & (arr <= limite_sup)]
    removidos = len(arr) - len(limpos)
    return limpos.tolist(), removidos


def calcular_rating_movel(eventos, datas_eventos, janela_eventos=20, janela_dias=60):
    """Rating Móvel Trade Certo: últimos N eventos dentro dos últimos M DIAS."""
    if len(eventos) == 0 or len(datas_eventos) == 0:
        return 0, 0

    hoje = datetime.now()
    data_limite = hoje - timedelta(days=janela_dias)

    eventos_recentes = []
    for i, dt in enumerate(datas_eventos):
        if isinstance(dt, str):
            try:
                dt = datetime.strptime(dt, '%Y-%m-%d')
            except:
                continue
        if dt >= data_limite:
            eventos_recentes.append(eventos[i])

    if len(eventos_recentes) > janela_eventos:
        eventos_recentes = eventos_recentes[-janela_eventos:]

    if len(eventos_recentes) == 0:
        return 0, 0

    wins = sum(1 for e in eventos_recentes if e)
    taxa = round((wins / len(eventos_recentes)) * 100, 2)
    return taxa, len(eventos_recentes)


def calcular_subteste(eventos, datas_eventos, janela_sub=20, janela_dias=60):
    """Sub-teste Trade Certo: janelas de 20 eventos dentro dos últimos 60 DIAS."""
    if len(eventos) == 0:
        return {'janelas': [], 'tendencia': 'insuficiente', 'alerta': False}

    hoje = datetime.now()
    data_limite = hoje - timedelta(days=janela_dias)

    eventos_recentes = []
    for i, dt in enumerate(datas_eventos):
        if isinstance(dt, str):
            try:
                dt = datetime.strptime(dt, '%Y-%m-%d')
            except:
                continue
        if dt >= data_limite:
            eventos_recentes.append(eventos[i])

    if len(eventos_recentes) < janela_sub:
        return {'janelas': [], 'tendencia': 'insuficiente', 'alerta': False}

    janelas = []
    for i in range(0, len(eventos_recentes) - janela_sub + 1, janela_sub):
        bloco = eventos_recentes[i:i + janela_sub]
        if len(bloco) >= janela_sub:
            wins = sum(1 for e in bloco if e)
            taxa = round((wins / len(bloco)) * 100, 2)
            janelas.append(taxa)

    if len(janelas) < 2:
        return {'janelas': janelas, 'tendencia': 'insuficiente', 'alerta': False}

    tendencia_queda = all(janelas[i] > janelas[i + 1] for i in range(len(janelas) - 1))
    queda_forte = (janelas[0] - janelas[-1]) > 10

    if tendencia_queda or queda_forte:
        return {'janelas': janelas, 'tendencia': 'enfraquecendo', 'alerta': True}
    elif janelas[-1] >= janelas[0]:
        return {'janelas': janelas, 'tendencia': 'estavel_ou_subindo', 'alerta': False}
    else:
        return {'janelas': janelas, 'tendencia': 'estavel', 'alerta': False}


def calcular_limite_volume(volume_medio, pct_max=2.0):
    """Quantidade máxima de ações baseada no volume médio."""
    if volume_medio <= 0:
        return 0
    return int(volume_medio * (pct_max / 100))


def verificar_volume_minimo(volumes_20d, volume_minimo):
    """Filtro eliminatório Trade Certo: volume mínimo dos últimos 20 pregões."""
    if len(volumes_20d) == 0:
        return False, 0
    vol_min = min(volumes_20d)
    return vol_min >= volume_minimo, vol_min


def verificar_preselecao(volume_medio, volume_medio_minimo):
    """Pré-seleção Trade Certo: volume médio acima do limiar."""
    return volume_medio >= volume_medio_minimo


# ============================================================
# OBTENÇÃO DE DADOS
# ============================================================

def obter_dados_historicos(ticker, anos=5):
    """Obtém dados históricos via BRAPI ou Yahoo Finance."""
    dados = None
    ticker_sa = f"{ticker}.SA"

    params = obter_parametros_estrategia()
    if params.get('data_fim') and params['data_fim'] != '':
        try:
            data_fim = datetime.strptime(params['data_fim'], '%Y-%m-%d')
        except:
            data_fim = datetime.now()
    else:
        data_fim = datetime.now()

    if params.get('data_inicio') and params['data_inicio'] != '':
        try:
            data_inicio = datetime.strptime(params['data_inicio'], '%Y-%m-%d')
        except:
            data_inicio = data_fim - timedelta(days=anos * 365)
    else:
        data_inicio = data_fim - timedelta(days=anos * 365)

    if CONFIG['BRAPI_TOKEN']:
        try:
            url = f"https://brapi.dev/api/quote/{ticker}"
            params_api = {
                'range': f'{anos}y',
                'interval': '1d',
                'token': CONFIG['BRAPI_TOKEN']
            }
            resp = requests.get(url, params=params_api, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                if 'results' in data and len(data['results']) > 0:
                    result = data['results'][0]
                    hist = result.get('historicalDataPrice', [])
                    if hist:
                        df = pd.DataFrame(hist)
                        df['date'] = pd.to_datetime(df['date'], unit='s')
                        df = df.set_index('date')
                        df = df.sort_index()
                        df = df.rename(columns={
                            'open': 'Open', 'high': 'High',
                            'low': 'Low', 'close': 'Close',
                            'volume': 'Volume'
                        })
                        df = df[(df.index >= data_inicio) & (df.index <= data_fim)]
                        if len(df) > 50:
                            dados = df
                            log(f'{ticker}: {len(df)} registros via BRAPI')
        except Exception as e:
            log(f'{ticker}: Erro BRAPI - {e}', 'erro')

    if dados is None:
        try:
            dados = yf.download(ticker_sa, start=data_inicio.strftime('%Y-%m-%d'),
                                end=data_fim.strftime('%Y-%m-%d'),
                                progress=False, auto_adjust=True)
            if len(dados) > 50:
                log(f'{ticker}: {len(dados)} registros via Yahoo')
            else:
                dados = None
        except Exception as e:
            log(f'{ticker}: Erro Yahoo - {e}', 'erro')

    return dados


def obter_preco_atual(ticker):
    """Obtém preço atual do ativo."""
    if CONFIG['BRAPI_TOKEN']:
        try:
            url = f"https://brapi.dev/api/quote/{ticker}"
            params_api = {'token': CONFIG['BRAPI_TOKEN']}
            resp = requests.get(url, params=params_api, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                if 'results' in data and len(data['results']) > 0:
                    r = data['results'][0]
                    return {
                        'preco': r.get('regularMarketPrice', 0),
                        'variacao': r.get('regularMarketChangePercent', 0),
                        'abertura': r.get('regularMarketOpen', 0),
                        'maxima': r.get('regularMarketDayHigh', 0),
                        'minima': r.get('regularMarketDayLow', 0),
                        'volume': r.get('regularMarketVolume', 0),
                        'fechamento_anterior': r.get('regularMarketPreviousClose', 0)
                    }
        except:
            pass

    try:
        t = yf.Ticker(f"{ticker}.SA")
        info = t.info
        return {
            'preco': info.get('regularMarketPrice', info.get('currentPrice', 0)),
            'variacao': info.get('regularMarketChangePercent', 0),
            'abertura': info.get('regularMarketOpen', 0),
            'maxima': info.get('regularMarketDayHigh', 0),
            'minima': info.get('regularMarketDayLow', 0),
            'volume': info.get('regularMarketVolume', 0),
            'fechamento_anterior': info.get('regularMarketPreviousClose', 0)
        }
    except:
        return None
    # ============================================================
# MOTOR DE ANÁLISE 100% TRADE CERTO (Ricardo Brasil)
# ============================================================

def analisar_formula(df, ticker, formula_nome, formula_num, faixas, tps, params, volume_medio_geral, volumes_20d):
    """Analisa UMA fórmula específica para um ativo."""
    padroes = []

    try:
        acerto_min = float(params.get('acerto_minimo', 75))
    except:
        acerto_min = 75
    try:
        ocorrencias_min = int(params.get('ocorrencias_minimo', 20))
    except:
        ocorrencias_min = 20
    try:
        ganho_medio_min = float(params.get('ganho_medio_minimo', 0.10))
    except:
        ganho_medio_min = 0.10
    try:
        rating_movel_min = float(params.get('rating_movel_minimo', 75))
    except:
        rating_movel_min = 75
    try:
        janela_eventos = int(params.get('rating_movel_janela_eventos', 20))
    except:
        janela_eventos = 20
    try:
        janela_dias = int(params.get('rating_movel_janela_dias', 60))
    except:
        janela_dias = 60
    try:
        pct_max_vol = float(params.get('pct_max_volume', 2.0))
    except:
        pct_max_vol = 2.0
    try:
        volume_min_diario = float(params.get('volume_minimo_diario', 100000))
    except:
        volume_min_diario = 100000

    vol_ok, vol_min_real = verificar_volume_minimo(volumes_20d, volume_min_diario)
    if not vol_ok:
        log(f'{ticker} | {formula_nome}: ELIMINADO - Volume mínimo {vol_min_real:,.0f} < {volume_min_diario:,.0f}', 'aviso')
        return []

    direcao = params.get('direcao', 'ambos')

    for faixa in faixas:
        for tp in tps:
            eventos_win = []
            datas_eventos = []
            ganhos = []
            perdas = []
            todos_retornos = []

            # FÓRMULA 1: Queda hoje → recuperação amanhã
            if formula_num == 1 and direcao in ['ambos', 'compra']:
                mask = (df['Retorno'] <= faixa[0]) & (df['Retorno'] >= faixa[1])
                for idx_pos in range(len(df) - 1):
                    if mask.iloc[idx_pos]:
                        preco_entrada = df['Close'].iloc[idx_pos]
                        preco_saida = df['Close'].iloc[idx_pos + 1]
                        retorno_op = ((preco_saida - preco_entrada) / preco_entrada) * 100
                        data_evento = df.index[idx_pos].strftime('%Y-%m-%d') if hasattr(df.index[idx_pos], 'strftime') else str(df.index[idx_pos])
                        todos_retornos.append(retorno_op)
                        datas_eventos.append(data_evento)
                        if retorno_op >= tp:
                            eventos_win.append(True)
                            ganhos.append(retorno_op)
                        else:
                            eventos_win.append(False)
                            perdas.append(retorno_op)

            # FÓRMULA 2: Queda manhã → recuperação tarde (intraday)
            elif formula_num == 2 and direcao in ['ambos', 'compra']:
                mask = (df['Var_Open_Low'] <= faixa[0]) & (df['Var_Open_Low'] >= faixa[1])
                dias = df[mask]
                for idx_label, row in dias.iterrows():
                    if row['Low'] > 0:
                        rec = ((row['Close'] - row['Low']) / row['Low']) * 100
                        data_evento = idx_label.strftime('%Y-%m-%d') if hasattr(idx_label, 'strftime') else str(idx_label)
                        todos_retornos.append(rec)
                        datas_eventos.append(data_evento)
                        if rec >= tp:
                            eventos_win.append(True)
                            ganhos.append(rec)
                        else:
                            eventos_win.append(False)
                            perdas.append(rec)

            # FÓRMULA 3: Abertura negativa → fechamento positivo dia seguinte
            elif formula_num == 3 and direcao in ['ambos', 'compra']:
                mask = (df['Var_Open_Close'] <= faixa[0]) & (df['Var_Open_Close'] >= faixa[1])
                dias = df[mask]
                for idx_label in dias.index:
                    idx_pos = df.index.get_loc(idx_label)
                    if idx_pos >= len(df) - 1:
                        continue
                    preco_entrada = df['Close'].iloc[idx_pos]
                    preco_saida = df['Close'].iloc[idx_pos + 1]
                    retorno_op = ((preco_saida - preco_entrada) / preco_entrada) * 100
                    data_evento = idx_label.strftime('%Y-%m-%d') if hasattr(idx_label, 'strftime') else str(idx_label)
                    todos_retornos.append(retorno_op)
                    datas_eventos.append(data_evento)
                    if retorno_op >= tp:
                        eventos_win.append(True)
                        ganhos.append(retorno_op)
                    else:
                        eventos_win.append(False)
                        perdas.append(retorno_op)

            # FÓRMULA 4: Queda forte → compra fechamento, vende abertura seguinte
            elif formula_num == 4 and direcao in ['ambos', 'compra']:
                mask = (df['Retorno'] <= faixa[0]) & (df['Retorno'] >= faixa[1])
                dias = df[mask]
                for idx_label in dias.index:
                    idx_pos = df.index.get_loc(idx_label)
                    if idx_pos >= len(df) - 1:
                        continue
                    preco_entrada = df['Close'].iloc[idx_pos]
                    preco_saida = df['Open'].iloc[idx_pos + 1]
                    retorno_op = ((preco_saida - preco_entrada) / preco_entrada) * 100
                    data_evento = idx_label.strftime('%Y-%m-%d') if hasattr(idx_label, 'strftime') else str(idx_label)
                    todos_retornos.append(retorno_op)
                    datas_eventos.append(data_evento)
                    if retorno_op >= tp:
                        eventos_win.append(True)
                        ganhos.append(retorno_op)
                    else:
                        eventos_win.append(False)
                        perdas.append(retorno_op)

            else:
                continue

            # PROCESSAR RESULTADOS — TABELA 8 COLUNAS TRADE CERTO
            total = len(eventos_win)
            if total < ocorrencias_min:
                continue

            wins = sum(1 for e in eventos_win if e)
            taxa = round((wins / total) * 100, 2)

            ganhos_limpos, outliers_ganho = remover_outliers(ganhos)
            perdas_limpas, outliers_perda = remover_outliers(perdas)
            todos_limpos, outliers_total = remover_outliers(todos_retornos)
            total_outliers = outliers_ganho + outliers_perda

            media_ganho = round(np.mean(ganhos_limpos), 4) if ganhos_limpos else 0
            media_perda = round(np.mean(perdas_limpas), 4) if perdas_limpas else 0
            resultado_medio = round(np.mean(todos_limpos), 4) if todos_limpos else 0
            ganho_maximo = round(max(ganhos), 4) if ganhos else 0
            perda_maxima = round(min(perdas), 4) if perdas else 0
            volume_minimo_periodo = min(volumes_20d) if volumes_20d else 0

            if resultado_medio < ganho_medio_min and ganho_medio_min > 0:
                continue

            if taxa < acerto_min:
                continue

            rm_taxa, rm_eventos = calcular_rating_movel(
                eventos_win, datas_eventos, janela_eventos, janela_dias
            )

            subteste = calcular_subteste(
                eventos_win, datas_eventos, janela_eventos, janela_dias
            )

            faixa_str = f'{faixa[0]}% a {faixa[1]}%'
            rating_ativo, acao_rating = atualizar_rating_status(
                ticker, formula_nome, faixa_str, rm_taxa, rating_movel_min
            )

            score = round(taxa * math.log(total + 1) * (resultado_medio + 0.01), 2)
            limite_vol = calcular_limite_volume(volume_medio_geral, pct_max_vol)

            padrao = {
                'codigo': ticker,
                'eventos': total,
                'taxa_acerto': taxa,
                'ganho_maximo': ganho_maximo,
                'perda_maxima': perda_maxima,
                'resultado_medio': resultado_medio,
                'volume_minimo': round(volume_minimo_periodo, 0),
                'volume_medio': round(volume_medio_geral, 0),
                'formula_num': formula_num,
                'formula_nome': formula_nome,
                'tipo': formula_nome,
                'direcao': 'COMPRA',
                'faixa': faixa_str,
                'faixa_min': faixa[1],
                'faixa_max': faixa[0],
                'tp': tp,
                'acertos': wins,
                'media_ganho': media_ganho,
                'media_perda': media_perda,
                'score': score,
                'outliers_removidos': total_outliers,
                'rating_movel': rm_taxa,
                'rating_movel_eventos': rm_eventos,
                'rating_movel_ativo': rating_ativo,
                'rating_acao': acao_rating,
                'subteste': subteste,
                'limite_volume': limite_vol,
                'volume_minimo_20d': round(volume_minimo_periodo, 0)
            }
            padroes.append(padrao)

    return padroes


def analisar_ativo(ticker):
    """Análise completa de um ativo — 100% Trade Certo."""
    log(f'Iniciando análise Trade Certo: {ticker}')

    params = obter_parametros_estrategia()
    anos = CONFIG['ANOS_HISTORICO']
    dados = obter_dados_historicos(ticker, anos)

    if dados is None or len(dados) < 50:
        log(f'{ticker}: Dados insuficientes', 'erro')
        return None

    if isinstance(dados.columns, pd.MultiIndex):
        dados.columns = [c[0] if isinstance(c, tuple) else c for c in dados.columns]

    df = dados.copy()
    df['Retorno'] = df['Close'].pct_change() * 100
    df['Var_Open_Close'] = ((df['Close'] - df['Open']) / df['Open']) * 100
    df['Var_Open_Low'] = ((df['Low'] - df['Open']) / df['Open']) * 100
    df['Var_Low_Close'] = ((df['Close'] - df['Low']) / df['Low']) * 100
    df['Volume_Media'] = df['Volume'].rolling(20).mean()

    volume_medio_geral = df['Volume'].mean() if 'Volume' in df.columns else 0
    volumes_20d = df['Volume'].tail(20).tolist() if 'Volume' in df.columns else []

    try:
        vol_medio_min_selecao = float(params.get('volume_medio_minimo_selecao', 500000))
    except:
        vol_medio_min_selecao = 500000

    if not verificar_preselecao(volume_medio_geral, vol_medio_min_selecao):
        log(f'{ticker}: DESCARTADO na pré-seleção — Volume médio {volume_medio_geral:,.0f} < {vol_medio_min_selecao:,.0f}', 'aviso')
        return {
            'ticker': ticker,
            'total_registros': len(df),
            'periodo': f"{df.index[0].strftime('%Y-%m-%d')} a {df.index[-1].strftime('%Y-%m-%d')}",
            'padroes': [],
            'padroes_por_formula': {},
            'total_padroes': 0,
            'melhor_padrao': None,
            'volume_medio': round(volume_medio_geral, 0),
            'descartado': True,
            'motivo_descarte': f'Volume médio ({volume_medio_geral:,.0f}) abaixo do mínimo ({vol_medio_min_selecao:,.0f})',
            'analisado_em': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        }

    faixas = [
        (-0.5, -1.0), (-1.0, -1.5), (-1.5, -2.0), (-2.0, -2.5),
        (-2.5, -3.0), (-3.0, -3.5), (-3.5, -4.0), (-4.0, -5.0),
        (-5.0, -6.0), (-6.0, -7.0), (-7.0, -8.0), (-8.0, -10.0)
    ]
    tps = [0.2, 0.3, 0.5, 0.7, 1.0, 1.2, 1.5, 1.7, 2.0]

    if params.get('pct_ganho') and params['pct_ganho'] != '':
        try:
            tp_custom = float(params['pct_ganho'])
            tps = [tp_custom]
        except:
            pass

    tipo_est = params.get('tipo_estrategia', 'todos')

    FORMULAS = {
        1: {'nome': 'F1: Queda→Recuperação', 'tipos': ['todos', 'fechamento']},
        2: {'nome': 'F2: Queda Manhã→Rec. Tarde', 'tipos': ['todos', 'intraday']},
        3: {'nome': 'F3: Abert.Neg→Fech.Pos', 'tipos': ['todos', 'fechamento']},
        4: {'nome': 'F4: Queda Forte→Abertura', 'tipos': ['todos', 'fechamento']}
    }

    todos_padroes = []
    padroes_por_formula = {}

    for f_num, f_info in FORMULAS.items():
        if tipo_est not in f_info['tipos']:
            continue

        formula_nome = f_info['nome']
        log(f'{ticker}: Analisando {formula_nome}...')

        padroes_formula = analisar_formula(
            df, ticker, formula_nome, f_num, faixas, tps,
            params, volume_medio_geral, volumes_20d
        )

        if CONFIG['FILTRO_80_20'] and len(padroes_formula) > 5:
            padroes_formula.sort(key=lambda x: x['score'], reverse=True)
            corte = max(1, int(len(padroes_formula) * 0.2))
            padroes_formula = padroes_formula[:corte]

        padroes_por_formula[formula_nome] = {
            'padroes': padroes_formula,
            'total': len(padroes_formula),
            'ativos': sum(1 for p in padroes_formula if p['rating_movel_ativo']),
            'pausados': sum(1 for p in padroes_formula if not p['rating_movel_ativo'])
        }

        todos_padroes.extend(padroes_formula)
        log(f'{ticker} | {formula_nome}: {len(padroes_formula)} padrões ({padroes_por_formula[formula_nome]["ativos"]} ativos, {padroes_por_formula[formula_nome]["pausados"]} pausados)')

    padroes_ativos = [p for p in todos_padroes if p['rating_movel_ativo']]

    resultado = {
        'ticker': ticker,
        'total_registros': len(df),
        'periodo': f"{df.index[0].strftime('%Y-%m-%d')} a {df.index[-1].strftime('%Y-%m-%d')}",
        'padroes': todos_padroes,
        'padroes_por_formula': padroes_por_formula,
        'total_padroes': len(todos_padroes),
        'total_padroes_ativos': len(padroes_ativos),
        'total_padroes_pausados': len(todos_padroes) - len(padroes_ativos),
        'melhor_padrao': max(padroes_ativos, key=lambda x: x['score']) if padroes_ativos else None,
        'volume_medio': round(volume_medio_geral, 0),
        'volume_minimo_20d': round(min(volumes_20d), 0) if volumes_20d else 0,
        'descartado': False,
        'analisado_em': datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    }

    log(f'{ticker}: Análise Trade Certo concluída — {len(todos_padroes)} padrões ({len(padroes_ativos)} ativos, {len(todos_padroes) - len(padroes_ativos)} pausados)')
    return resultado


# ============================================================
# MONITORAMENTO EM TEMPO REAL — TRADE CERTO
# ============================================================

def verificar_sinais(ticker):
    """Verifica sinais ativos — respeita Rating Móvel e Parar/Reativar."""
    if ticker not in estado['resultados']:
        return []

    resultado = estado['resultados'][ticker]

    if resultado.get('descartado', False):
        return []

    preco_info = obter_preco_atual(ticker)
    if not preco_info or preco_info['preco'] <= 0:
        return []

    sinais = []
    variacao = preco_info['variacao']
    preco = preco_info['preco']
    volume_atual = preco_info.get('volume', 0)

    params = obter_parametros_estrategia()
    try:
        pct_max_vol = float(params.get('pct_max_volume', 2.0))
    except:
        pct_max_vol = 2.0

    capital = estado['gestao_risco'].get('capital', 5000)
    risco_pct = estado['gestao_risco'].get('risco_por_operacao', 2.0)
    risco_valor = capital * (risco_pct / 100)

    for padrao in resultado.get('padroes', []):
        faixa_min = padrao['faixa_min']
        faixa_max = padrao['faixa_max']

        if not (faixa_min <= variacao <= faixa_max):
            continue

        if not padrao.get('rating_movel_ativo', True):
            log(f'{ticker}: {padrao["formula_nome"]} | {padrao["faixa"]} — PAUSADO (Rating {padrao["rating_movel"]}%)', 'aviso')
            continue

        esta_ativo, info_rating = verificar_rating_ativo(
            ticker, padrao['formula_nome'], padrao['faixa']
        )
        if not esta_ativo:
            log(f'{ticker}: {padrao["formula_nome"]} | {padrao["faixa"]} — PAUSADO no rating_status', 'aviso')
            continue

        tp_valor = round(preco * (1 + padrao['tp'] / 100), 2)

        if padrao['tp'] > 0:
            risco_por_acao = preco * (padrao['tp'] / 100)
            if risco_por_acao > 0:
                quantidade = int(risco_valor / risco_por_acao)
            else:
                quantidade = 1
        else:
            quantidade = 1

        if quantidade > 0:
            sl_por_acao = risco_valor / quantidade
            sl_valor = round(preco - sl_por_acao, 2)
        else:
            sl_valor = round(preco * 0.98, 2)

        volume_medio = padrao.get('volume_medio', 0)
        limite_vol = calcular_limite_volume(volume_medio, pct_max_vol)
        if limite_vol > 0 and quantidade > limite_vol:
            quantidade_original = quantidade
            quantidade = limite_vol
            if quantidade > 0:
                sl_por_acao = risco_valor / quantidade
                sl_valor = round(preco - sl_por_acao, 2)
            log(f'{ticker}: Qtd reduzida {quantidade_original}→{quantidade} (limite volume {pct_max_vol}%)')

        sinal = {
            'ticker': ticker,
            'formula_num': padrao['formula_num'],
            'formula_nome': padrao['formula_nome'],
            'tipo': padrao['tipo'],
            'direcao': padrao['direcao'],
            'entrada': preco,
            'tp': tp_valor,
            'sl': sl_valor,
            'quantidade': max(1, quantidade),
            'tp_pct': padrao['tp'],
            'taxa_acerto': padrao['taxa_acerto'],
            'eventos': padrao['eventos'],
            'ganho_maximo': padrao['ganho_maximo'],
            'perda_maxima': padrao['perda_maxima'],
            'resultado_medio': padrao['resultado_medio'],
            'volume_minimo': padrao['volume_minimo'],
            'volume_medio': padrao['volume_medio'],
            'score': padrao['score'],
            'media_ganho': padrao.get('media_ganho', 0),
            'media_perda': padrao.get('media_perda', 0),
            'outliers_removidos': padrao.get('outliers_removidos', 0),
            'rating_movel': padrao.get('rating_movel', 0),
            'rating_movel_ativo': padrao.get('rating_movel_ativo', True),
            'rating_acao': padrao.get('rating_acao', ''),
            'subteste': padrao.get('subteste', {}),
            'limite_volume': limite_vol,
            'volume_atual': volume_atual,
            'volume_minimo_20d': padrao.get('volume_minimo_20d', 0),
            'variacao_atual': round(variacao, 2),
            'faixa': padrao['faixa'],
            'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'risco_valor': round(risco_valor, 2)
        }
        sinais.append(sinal)

    return sinais


def loop_monitoramento():
    """Loop principal de monitoramento."""
    while estado['monitorando']:
        hora_atual = datetime.now().hour

        if CONFIG['HORARIO_ABERTURA'] <= hora_atual < CONFIG['HORARIO_FECHAMENTO']:
            for ticker in CONFIG['ATIVOS']:
                if not estado['monitorando']:
                    break
                try:
                    sinais = verificar_sinais(ticker)
                    for sinal in sinais:
                        ja_existe = any(
                            s['ticker'] == sinal['ticker'] and
                            s['formula_nome'] == sinal['formula_nome'] and
                            s['faixa'] == sinal['faixa'] and
                            s['timestamp'][:10] == sinal['timestamp'][:10]
                            for s in estado['sinais_ativos']
                        )
                        if not ja_existe:
                            estado['sinais_ativos'].append(sinal)
                            log(f"SINAL: {sinal['direcao']} {sinal['ticker']} | {sinal['formula_nome']} @ {sinal['entrada']} | TP: {sinal['tp']} | SL: {sinal['sl']} | Rating: {sinal['rating_movel']}%")
                except Exception as e:
                    log(f'Erro monitorando {ticker}: {e}', 'erro')

            estado['ultima_atualizacao'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

            hoje = datetime.now().strftime('%Y-%m-%d')
            estado['sinais_ativos'] = [
                s for s in estado['sinais_ativos']
                if s['timestamp'][:10] == hoje
            ]
        else:
            log(f'Fora do horário de mercado ({CONFIG["HORARIO_ABERTURA"]}h-{CONFIG["HORARIO_FECHAMENTO"]}h)')

        hora = datetime.now().hour
        minuto = datetime.now().minute
        if hora == 17 and minuto < 2:
            verificar_historico_sinais()

        time.sleep(CONFIG['INTERVALO_MONITOR'])


def verificar_historico_sinais():
    """Verifica sinais do dia e classifica como WIN/LOSS/SEM ENTRADA."""
    hoje = datetime.now().strftime('%Y-%m-%d')
    sinais_hoje = [s for s in estado['sinais_ativos'] if s['timestamp'][:10] == hoje]

    for sinal in sinais_hoje:
        ja_registrado = any(
            h['ticker'] == sinal['ticker'] and
            h['formula_nome'] == sinal['formula_nome'] and
            h['faixa'] == sinal.get('faixa', '') and
            h['data'] == hoje
            for h in estado['historico_sinais']
        )
        if ja_registrado:
            continue

        try:
            preco_info = obter_preco_atual(sinal['ticker'])
            if preco_info:
                preco_fechamento = preco_info['preco']
                maxima = preco_info.get('maxima', 0)
                minima = preco_info.get('minima', 0)

                resultado_sinal = {
                    'ticker': sinal['ticker'],
                    'formula_num': sinal.get('formula_num', 0),
                    'formula_nome': sinal.get('formula_nome', ''),
                    'tipo': sinal['tipo'],
                    'direcao': sinal['direcao'],
                    'entrada': sinal['entrada'],
                    'tp': sinal['tp'],
                    'sl': sinal['sl'],
                    'quantidade': sinal['quantidade'],
                    'taxa_acerto': sinal['taxa_acerto'],
                    'rating_movel': sinal.get('rating_movel', 0),
                    'resultado_medio': sinal.get('resultado_medio', 0),
                    'data': hoje,
                    'fechamento': preco_fechamento,
                    'maxima': maxima,
                    'minima': minima,
                    'faixa': sinal.get('faixa', '')
                }

                if sinal['direcao'] == 'COMPRA':
                    if maxima >= sinal['tp']:
                        resultado_sinal['resultado'] = 'WIN'
                        resultado_sinal['lucro'] = round((sinal['tp'] - sinal['entrada']) * sinal['quantidade'], 2)
                    elif minima <= sinal['sl']:
                        resultado_sinal['resultado'] = 'LOSS'
                        resultado_sinal['lucro'] = round((sinal['sl'] - sinal['entrada']) * sinal['quantidade'], 2)
                    else:
                        resultado_sinal['resultado'] = 'SEM ENTRADA'
                        resultado_sinal['lucro'] = 0
                else:
                    resultado_sinal['resultado'] = 'SEM ENTRADA'
                    resultado_sinal['lucro'] = 0

                estado['historico_sinais'].append(resultado_sinal)
                log(f"Histórico: {sinal['ticker']} | {sinal.get('formula_nome','')} — {resultado_sinal['resultado']} (R${resultado_sinal['lucro']})")

        except Exception as e:
            log(f"Erro verificando histórico {sinal['ticker']}: {e}", 'erro')
            # ============================================================
# ENDPOINTS DA API
# ============================================================

@app.route('/')
def index():
    return send_from_directory('.', 'index.html')


@app.route('/api/status')
def api_status():
    total_padroes = sum(r.get('total_padroes', 0) for r in estado['resultados'].values())
    total_ativos = sum(r.get('total_padroes_ativos', 0) for r in estado['resultados'].values())
    total_pausados = sum(r.get('total_padroes_pausados', 0) for r in estado['resultados'].values())
    descartados = sum(1 for r in estado['resultados'].values() if r.get('descartado', False))

    return jsonify({
        'monitorando': estado['monitorando'],
        'ativos_analisados': len(estado['resultados']),
        'sinais_ativos': len(estado['sinais_ativos']),
        'ultima_atualizacao': estado['ultima_atualizacao'],
        'total_ativos': len(CONFIG['ATIVOS']),
        'ativos': CONFIG['ATIVOS'],
        'horario_abertura': CONFIG['HORARIO_ABERTURA'],
        'horario_fechamento': CONFIG['HORARIO_FECHAMENTO'],
        'total_padroes': total_padroes,
        'total_padroes_ativos': total_ativos,
        'total_padroes_pausados': total_pausados,
        'ativos_descartados_preselecao': descartados
    })


@app.route('/api/analisar', methods=['POST'])
def api_analisar():
    data = request.json or {}
    ticker = data.get('ticker', '').upper()
    if not ticker:
        return jsonify({'erro': 'Ticker não informado'}), 400
    resultado = analisar_ativo(ticker)
    if resultado:
        estado['resultados'][ticker] = resultado
        return jsonify(resultado)
    return jsonify({'erro': f'Não foi possível analisar {ticker}'}), 500


@app.route('/api/analisar_todos', methods=['POST'])
def api_analisar_todos():
    resultados = {}
    total = len(CONFIG['ATIVOS'])
    for i, ticker in enumerate(CONFIG['ATIVOS']):
        log(f'Analisando {ticker} ({i + 1}/{total})...')
        resultado = analisar_ativo(ticker)
        if resultado:
            estado['resultados'][ticker] = resultado
            resultados[ticker] = resultado
    return jsonify({
        'total_analisados': len(resultados),
        'resultados': resultados
    })


@app.route('/api/sinais')
def api_sinais():
    return jsonify(estado['sinais_ativos'])


@app.route('/api/historico')
def api_historico():
    return jsonify(estado['historico_sinais'])


@app.route('/api/historico/verificar', methods=['POST'])
def api_verificar_historico():
    verificar_historico_sinais()
    return jsonify({'status': 'ok', 'total': len(estado['historico_sinais'])})


@app.route('/api/historico/limpar', methods=['POST'])
def api_limpar_historico():
    estado['historico_sinais'] = []
    return jsonify({'status': 'ok'})


@app.route('/api/monitor/iniciar', methods=['POST'])
def api_iniciar_monitor():
    if not estado['monitorando']:
        if not estado['resultados']:
            return jsonify({'erro': 'Analise os ativos antes de monitorar'}), 400
        estado['monitorando'] = True
        estado['thread_monitor'] = threading.Thread(target=loop_monitoramento, daemon=True)
        estado['thread_monitor'].start()
        log('Monitor iniciado')
    return jsonify({'status': 'monitorando'})


@app.route('/api/monitor/parar', methods=['POST'])
def api_parar_monitor():
    estado['monitorando'] = False
    log('Monitor parado')
    return jsonify({'status': 'parado'})


@app.route('/api/precos')
def api_precos():
    precos = {}
    for ticker in CONFIG['ATIVOS']:
        preco = obter_preco_atual(ticker)
        if preco:
            precos[ticker] = preco
    return jsonify(precos)


@app.route('/api/preco/<ticker>')
def api_preco_ticker(ticker):
    preco = obter_preco_atual(ticker.upper())
    if preco:
        return jsonify(preco)
    return jsonify({'erro': 'Preço não disponível'}), 404


@app.route('/api/logs')
def api_logs():
    return jsonify(estado['logs'][-100:])


@app.route('/api/resultados')
def api_resultados():
    return jsonify(estado['resultados'])


@app.route('/api/resultado/<ticker>')
def api_resultado_ticker(ticker):
    ticker = ticker.upper()
    if ticker in estado['resultados']:
        return jsonify(estado['resultados'][ticker])
    return jsonify({'erro': 'Ativo não analisado'}), 404


@app.route('/api/rating_status')
def api_rating_status():
    return jsonify(estado['rating_status'])


# ============================================================
# ENDPOINTS - GESTÃO DE RISCO
# ============================================================

@app.route('/api/gestao', methods=['GET'])
def api_gestao_get():
    return jsonify(estado['gestao_risco'])


@app.route('/api/gestao', methods=['POST'])
def api_gestao_post():
    data = request.json or {}
    for k in ['capital', 'risco_por_operacao', 'max_operacoes_dia', 'max_exposicao']:
        if k in data:
            try:
                estado['gestao_risco'][k] = float(data[k])
            except:
                pass
    log(f"Gestão de risco atualizada: {estado['gestao_risco']}")
    return jsonify(estado['gestao_risco'])


# ============================================================
# ENDPOINTS - ESTRATÉGIA
# ============================================================

@app.route('/api/estrategia', methods=['GET'])
def api_estrategia_get():
    return jsonify(ESTRATEGIA_CONFIG if ESTRATEGIA_CONFIG else ESTRATEGIA_PADRAO)


@app.route('/api/estrategia', methods=['POST'])
def api_estrategia_post():
    data = request.json or {}
    config = ESTRATEGIA_PADRAO.copy()
    for k in config.keys():
        if k in data:
            config[k] = data[k]
    salvar_estrategia(config)
    return jsonify(config)


@app.route('/api/estrategia/reset', methods=['POST'])
def api_estrategia_reset():
    salvar_estrategia(ESTRATEGIA_PADRAO.copy())
    return jsonify(ESTRATEGIA_PADRAO)


# ============================================================
# ENDPOINTS - CONFIGURAÇÃO
# ============================================================

@app.route('/api/config', methods=['GET'])
def api_config_get():
    return jsonify({
        'brapi_token': CONFIG['BRAPI_TOKEN'],
        'ativos': CONFIG['ATIVOS'],
        'intervalo': CONFIG['INTERVALO_MONITOR'],
        'horario_abertura': CONFIG['HORARIO_ABERTURA'],
        'horario_fechamento': CONFIG['HORARIO_FECHAMENTO']
    })


@app.route('/api/config', methods=['POST'])
def api_config_post():
    data = request.json or {}
    if 'brapi_token' in data:
        CONFIG['BRAPI_TOKEN'] = data['brapi_token']
    if 'intervalo' in data:
        try:
            CONFIG['INTERVALO_MONITOR'] = int(data['intervalo'])
        except:
            pass
    log('Configuração atualizada')
    return jsonify({'status': 'ok'})


@app.route('/api/ativos', methods=['GET'])
def api_ativos_get():
    return jsonify(CONFIG['ATIVOS'])


@app.route('/api/ativos/adicionar', methods=['POST'])
def api_ativos_adicionar():
    data = request.json or {}
    ticker = data.get('ticker', '').upper()
    if ticker and ticker not in CONFIG['ATIVOS']:
        CONFIG['ATIVOS'].append(ticker)
        log(f'Ativo adicionado: {ticker}')
    return jsonify(CONFIG['ATIVOS'])


@app.route('/api/ativos/remover', methods=['POST'])
def api_ativos_remover():
    data = request.json or {}
    ticker = data.get('ticker', '').upper()
    if ticker in CONFIG['ATIVOS']:
        CONFIG['ATIVOS'].remove(ticker)
        if ticker in estado['resultados']:
            del estado['resultados'][ticker]
        log(f'Ativo removido: {ticker}')
    return jsonify(CONFIG['ATIVOS'])


@app.route('/api/teste')
def api_teste():
    return jsonify({
        'status': 'online',
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'versao': '4.0 - 100% Trade Certo'
    })


# ============================================================
# BACKUP
# ============================================================

@app.route('/api/backup/criar', methods=['POST'])
def api_backup_criar():
    backup = {
        'timestamp': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'config': {
            'brapi_token': CONFIG['BRAPI_TOKEN'],
            'ativos': CONFIG['ATIVOS']
        },
        'gestao_risco': estado['gestao_risco'],
        'estrategia': ESTRATEGIA_CONFIG,
        'historico_sinais': estado['historico_sinais'],
        'rating_status': estado['rating_status']
    }
    nome = f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    try:
        with open(nome, 'w') as f:
            json.dump(backup, f, indent=2)
        log(f'Backup criado: {nome}')
        return jsonify({'status': 'ok', 'arquivo': nome})
    except Exception as e:
        return jsonify({'erro': str(e)}), 500


@app.route('/api/backup/restaurar', methods=['POST'])
def api_backup_restaurar():
    data = request.json or {}
    nome = data.get('arquivo', '')
    try:
        with open(nome, 'r') as f:
            backup = json.load(f)
        if 'config' in backup:
            CONFIG['BRAPI_TOKEN'] = backup['config'].get('brapi_token', '')
            CONFIG['ATIVOS'] = backup['config'].get('ativos', CONFIG['ATIVOS'])
        if 'gestao_risco' in backup:
            estado['gestao_risco'] = backup['gestao_risco']
        if 'estrategia' in backup:
            salvar_estrategia(backup['estrategia'])
        if 'historico_sinais' in backup:
            estado['historico_sinais'] = backup['historico_sinais']
        if 'rating_status' in backup:
            estado['rating_status'] = backup['rating_status']
            salvar_rating_status()
        log(f'Backup restaurado: {nome}')
        return jsonify({'status': 'ok'})
    except Exception as e:
        return jsonify({'erro': str(e)}), 500


@app.route('/api/backup/listar')
def api_backup_listar():
    backups = []
    for f in os.listdir('.'):
        if f.startswith('backup_') and f.endswith('.json'):
            stat = os.stat(f)
            backups.append({
                'arquivo': f,
                'tamanho': stat.st_size,
                'data': datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
            })
    backups.sort(key=lambda x: x['data'], reverse=True)
    return jsonify(backups)


@app.route('/api/backup/excluir', methods=['POST'])
def api_backup_excluir():
    data = request.json or {}
    nome = data.get('arquivo', '')
    try:
        if os.path.exists(nome) and nome.startswith('backup_'):
            os.remove(nome)
            log(f'Backup excluído: {nome}')
            return jsonify({'status': 'ok'})
        return jsonify({'erro': 'Arquivo não encontrado'}), 404
    except Exception as e:
        return jsonify({'erro': str(e)}), 500


# ============================================================
# INICIALIZAÇÃO
# ============================================================

carregar_estrategia()
carregar_rating_status()

if __name__ == '__main__':
    log('Radar Estatístico B3 v4.0 — 100% Trade Certo — Iniciado')
    app.run(host='0.0.0.0', port=5000, debug=False)