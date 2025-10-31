from flask import Flask, render_template, request, redirect, url_for, jsonify, send_file
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain.memory import ConversationBufferMemory
from langchain.chains import ConversationChain
from langchain.prompts import PromptTemplate
import os
import json
from datetime import datetime, timedelta
import requests
import time
from threading import Thread
import base64
import pandas as pd
from urllib.parse import urlencode
import webbrowser
import re

app = Flask(__name__)

# === CONFIGURAÇÕES ===
API_KEY = "AIzaSyCSduByYuPMeut37D1fn65leQ5GulpgC34"
MODEL_NAME = "models/gemini-1.5-flash-latest"
PEDIDOS_JSON_PATH = os.path.join("data", "pedidos_completo.json")
NOTAS_JSON_PATH = os.path.join("data", "notas_emitidas.json")
os.makedirs("data", exist_ok=True)

# Configurações da API Bling (OAuth2) para pedidos
CLIENT_ID = "54880375831e7a3c26d9e5a0ea348a34373ef2e2"
CLIENT_SECRET = "7df47622d792cd0c232874eef7e05852330ee4839c4a0d8cf34ba655cc10"
REDIRECT_URI = "https://www.bling.com.br/Api/v3/oauth/authorize?response_type=code&client_id=54880375831e7a3c26d9e5a0ea348a34373ef2e2"
TOKEN_FILE = os.path.join("data", "bling_token.json")
BLING_BASE_URL = "https://www.bling.com.br/Api/v3"

# Configurações da API Bling (OAuth2) para notas fiscais
CLIENT_ID_NF = "82c63b07271da627cec9ded476a41426151f832b"
CLIENT_SECRET_NF = "a424af1a7044154684d162e22be63a869b76bd34f17c52e083274391b003"
REDIRECT_URI_NF = "http://localhost/callback"
TOKEN_FILE_NF = os.path.join("data", "bling_token_nf.json")
NOTAS_URL = "https://api.bling.com.br/Api/v3/nfe"
NOTA_INDIVIDUAL_URL = "https://api.bling.com.br/Api/v3/nfe/{id}"
TOKEN_URL = "https://www.bling.com.br/Api/v3/oauth/token"
AUTH_URL = "https://www.bling.com.br/Api/v3/oauth/authorize"

# Variáveis globais
atualizando_dados = False
atualizando_notas = False
ultima_atualizacao = None
ultima_atualizacao_notas = None
pedidos = []
notas_emitidas = []
PASTA_SALVAR = os.path.join("data", "notas_fiscais")
os.makedirs(PASTA_SALVAR, exist_ok=True)

# === FUNÇÕES DE AUTENTICAÇÃO BLING (PEDIDOS) ===
def get_basic_auth_header():
    creds = f"{CLIENT_ID}:{CLIENT_SECRET}"
    b64_creds = base64.b64encode(creds.encode()).decode()
    return {"Authorization": f"Basic {b64_creds}"}

def salvar_token(token_data):
    with open(TOKEN_FILE, "w") as f:
        json.dump(token_data, f)

def carregar_token():
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r") as f:
            return json.load(f)
    return None

def get_access_token_with_auth_code(auth_code):
    url = f"{BLING_BASE_URL}/oauth/token"
    headers = get_basic_auth_header()
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    data = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": REDIRECT_URI
    }
    response = requests.post(url, headers=headers, data=data)
    if response.status_code != 200:
        raise Exception(f"Erro ao obter token: {response.status_code} {response.text}")
    token_data = response.json()
    salvar_token(token_data)
    return token_data

def refresh_access_token(refresh_token):
    url = f"{BLING_BASE_URL}/oauth/token"
    headers = get_basic_auth_header()
    headers["Content-Type"] = "application/x-www-form-urlencoded"
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "redirect_uri": REDIRECT_URI
    }
    response = requests.post(url, headers=headers, data=data)
    if response.status_code != 200:
        raise Exception(f"Erro ao renovar token: {response.status_code} {response.text}")
    token_data = response.json()
    salvar_token(token_data)
    return token_data

def get_valid_token():
    token_data = carregar_token()
    if not token_data:
        auth_code = input("Por favor, cole o código de autorização do Bling: ")
        token_data = get_access_token_with_auth_code(auth_code)
    
    # Verifica se o token está expirado ou prestes a expirar
    if datetime.now().timestamp() > token_data.get("expires_at", 0) - 60:
        token_data = refresh_access_token(token_data["refresh_token"])
    
    return token_data["access_token"]

# === FUNÇÕES DE AUTENTICAÇÃO BLING (NOTAS FISCAIS) ===
def get_basic_auth_header_nf():
    """Gera o header de autenticação básica para o Bling (Notas Fiscais)"""
    credentials = f"{CLIENT_ID_NF}:{CLIENT_SECRET_NF}"
    encoded_credentials = base64.b64encode(credentials.encode('utf-8')).decode('utf-8')
    return f"Basic {encoded_credentials}"

def carregar_token_nf():
    if os.path.exists(TOKEN_FILE_NF):
        with open(TOKEN_FILE_NF, "r", encoding="utf-8") as f:
            return json.load(f)
    return None

def salvar_token_nf(data):
    if "expires_in" in data:
        data["expires_at"] = int(datetime.now().timestamp()) + int(data["expires_in"])
    with open(TOKEN_FILE_NF, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)

def fazer_autenticacao_inicial_nf():
    """Realiza a autenticação OAuth2 inicial para notas fiscais"""
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID_NF,
        "redirect_uri": REDIRECT_URI_NF,
        "scope": "oob"
    }
    
    auth_url = f"{AUTH_URL}?{urlencode(params)}"
    print(f"🔗 Abrindo navegador para autenticação: {auth_url}")
    webbrowser.open(auth_url)
    
    print("\n📋 Depois de autenticar, você será redirecionado para uma URL como:")
    print("http://localhost/callback?code=SEU_CODIGO_AQUI")
    print("\n🔑 Cole o código de autorização abaixo:")
    authorization_code = input("Código: ").strip()
    
    return obter_token_inicial_nf(authorization_code)

def obter_token_inicial_nf(authorization_code):
    """Obtém o token inicial usando o código de autorização (Notas Fiscales)"""
    headers = {
        "Authorization": get_basic_auth_header_nf(),
        "Content-Type": "application/x-www-form-urlencoded"
    }
    
    payload = {
        "grant_type": "authorization_code",
        "code": authorization_code,
        "redirect_uri": REDIRECT_URI_NF
    }
    
    try:
        response = requests.post(TOKEN_URL, data=payload, headers=headers, timeout=30)
        
        if response.status_code == 200:
            token_data = response.json()
            salvar_token_nf(token_data)
            print("✅ Autenticação realizada com sucesso!")
            print(f"📝 Token salvo em: {TOKEN_FILE_NF}")
            return token_data
        else:
            print(f"❌ Erro na autenticação: {response.status_code}")
            print(f"Resposta: {response.text}")
            return None
            
    except Exception as e:
        print(f"❌ Erro: {e}")
        return None

def atualizar_token_nf(refresh_token):
    """Função corrigida para atualizar token (Notas Fiscais)"""
    headers = {
        "Authorization": get_basic_auth_header_nf(),
        "Content-Type": "application/x-www-form-urlencoded"
    }
    
    payload = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token
    }
    
    try:
        response = requests.post(TOKEN_URL, data=payload, headers=headers, timeout=30)
        response_data = response.json()
        
        if response.status_code == 200:
            token_data = response_data
            salvar_token_nf(token_data)
            print("✅ Token atualizado com sucesso!")
            return token_data
        else:
            error_msg = response_data.get('error', {}).get('message', 'Erro desconhecido')
            print(f"❌ Erro ao atualizar token: {error_msg}")
            print(f"Resposta completa: {response_data}")
            
            # Se o refresh token estiver inválido, pede nova autenticação
            if "invalid_grant" in error_msg or "refresh_token" in error_msg:
                print("🔄 Refresh token inválido, iniciando nova autenticação...")
                return fazer_autenticacao_inicial_nf()
            
            raise Exception(f"Erro ao atualizar token: {error_msg}")
            
    except Exception as e:
        print(f"❌ Exceção ao atualizar token: {str(e)}")
        raise

def get_valid_token_nf():
    """Obtém um token válido, renovando se necessário (Notas Fiscais)"""
    token_data = carregar_token_nf()
    
    if not token_data:
        print("❌ Token não encontrado. Iniciando autenticação...")
        return fazer_autenticacao_inicial_nf()
    
    # Verifica se o token expirou (com margem de 60 segundos)
    if datetime.now().timestamp() > (token_data.get("expires_at", 0) - 60):
        print("🔑 Token expirado ou prestes a expirar, atualizando...")
        try:
            if "refresh_token" in token_data:
                return atualizar_token_nf(token_data["refresh_token"])
            else:
                print("❌ Refresh token não disponível. Iniciando nova autenticação...")
                return fazer_autenticacao_inicial_nf()
        except Exception as e:
            print(f"❌ Falha ao atualizar token: {e}")
            return fazer_autenticacao_inicial_nf()
    
    return token_data

# === FUNÇÕES PARA BAIXAR DADOS DO BLING (PEDIDOS) ===
def baixar_pedidos_bling():
    global pedidos, atualizando_dados, ultima_atualizacao
    
    atualizando_dados = True
    try:
        access_token = get_valid_token()
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}"
        }
        
        data_fim = datetime.now()
        data_inicio = data_fim - timedelta(days=30)  # Últimos 30 dias
        
        todos_pedidos = []
        pagina = 1
        
        while True:
            params = {
                "dataInicial": data_inicio.strftime("%d/%m/%Y"),
                "dataFinal": data_fim.strftime("%d/%m/%Y"),
                "pagina": pagina,
                "detalhado": "true"
            }
            
            response = requests.get(
                f"{BLING_BASE_URL}/pedidos/vendas",
                headers=headers,
                params=params
            )
            
            if response.status_code == 401:
                # Token pode ter expirado, tentar renovar
                token_data = refresh_access_token(carregar_token()["refresh_token"])
                headers["Authorization"] = f"Bearer {token_data['access_token']}"
                response = requests.get(
                    f"{BLING_BASE_URL}/pedidos/vendas",
                    headers=headers,
                    params=params
                )
            
            if response.status_code == 429:
                time.sleep(1)
                continue
                
            if response.status_code != 200:
                break
                
            dados = response.json().get("data", [])
            if not dados:
                break
                
            todos_pedidos.extend(dados)
            pagina += 1
            time.sleep(0.5)
        
        # Salvar no arquivo local
        with open(PEDIDOS_JSON_PATH, 'w', encoding='utf-8') as f:
            json.dump(todos_pedidos, f, ensure_ascii=False, indent=2)
        
        pedidos = todos_pedidos
        ultima_atualizacao = datetime.now()
        print(f"✅ Dados de pedidos atualizados. Total de pedidos: {len(pedidos)}")
        
    except Exception as e:
        print(f"❌ Erro ao baixar pedidos: {str(e)}")
    finally:
        atualizando_dados = False

# === FUNÇÕES PARA BAIXAR NOTAS FISCAIS EMITIDAS ===
def baixar_notas_emitidas():
    """Baixa todas as notas fiscais emitidas e salva localmente"""
    global notas_emitidas, atualizando_notas, ultima_atualizacao_notas
    
    atualizando_notas = True
    try:
        print("🔄 Iniciando atualização de notas fiscais emitidas...")
        
        # Obtém token válido
        token_data = get_valid_token_nf()
        if not token_data:
            print("❌ Não foi possível obter token válido para notas fiscais")
            return
        
        access_token = token_data["access_token"]
        headers = {
            "Authorization": f"Bearer {access_token}", 
            "accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        
        # Buscar dos últimos 90 dias para garantir cobertura completa
        data_fim = datetime.now()
        data_inicio = data_fim - timedelta(days=90)
        
        data_inicio_bling = f"{data_inicio.strftime('%Y-%m-%d')} 00:00:00"
        data_fim_bling = f"{data_fim.strftime('%Y-%m-%d')} 23:59:59"
        
        print(f"🔍 Buscando notas emitidas de {data_inicio.strftime('%d/%m/%Y')} a {data_fim.strftime('%d/%m/%Y')}...")
        
        # Buscar notas com paginação robusta
        todas_notas = []
        pagina = 1
        max_paginas = 50  # Limite de segurança
        
        while pagina <= max_paginas:
            print(f"📄 Buscando página {pagina} de notas fiscais...")
            
            try:
                params = {
                    "limite": 100,
                    "pagina": pagina,
                    "tipo": "0",  # 0 = Notas de saída (emitidas)
                    "dataEmissaoInicial": data_inicio_bling,
                    "dataEmissaoFinal": data_fim_bling
                }
                
                response = requests.get(NOTAS_URL, headers=headers, params=params, timeout=60)
                
                # Tratamento de erros de autenticação
                if response.status_code == 401:
                    print("🔑 Token expirado, atualizando...")
                    token_data = get_valid_token_nf()
                    if token_data:
                        access_token = token_data["access_token"]
                        headers["Authorization"] = f"Bearer {access_token}"
                        continue  # Tenta a mesma página novamente
                    else:
                        print("❌ Falha ao renovar token")
                        break
                
                # Tratamento de rate limiting
                if response.status_code == 429:
                    print("⏳ Rate limit atingido, aguardando 5 segundos...")
                    time.sleep(5)
                    continue
                
                # Outros erros HTTP
                if response.status_code != 200:
                    print(f"❌ Erro {response.status_code} na busca de notas")
                    break
                
                # Processar resposta
                dados = response.json()
                notas = dados.get("data", [])
                
                if not notas:
                    print("⏹️ Nenhuma nota adicional encontrada")
                    break
                
                print(f"✅ Página {pagina}: {len(notas)} notas encontradas")
                
                # Processar cada nota
                notas_processadas_pagina = 0
                for nota in notas:
                    try:
                        # Extrair dados principais
                        valor_nota = nota.get('valor')
                        data_emissao = nota.get('dataEmissao')
                        numero_nota = nota.get('numero')
                        id_nota = nota.get('id')
                        
                        # Validar dados obrigatórios
                        if not valor_nota or not data_emissao:
                            continue
                        
                        # Converter valor para float
                        try:
                            if isinstance(valor_nota, str):
                                valor_nota = valor_nota.replace('R$', '').replace('.', '').replace(',', '.').strip()
                            valor_float = float(valor_nota)
                        except (ValueError, TypeError):
                            continue
                        
                        # Extrair situação
                        situacao = nota.get("situacao", {})
                        if isinstance(situacao, dict):
                            situacao_valor = situacao.get('valor', 'Desconhecida')
                        else:
                            situacao_valor = str(situacao)
                        
                        # Criar objeto processado
                        nota_processada = {
                            "id": id_nota,
                            "numero": numero_nota,
                            "valorNota": valor_float,
                            "dataEmissao": data_emissao,
                            "situacao": situacao_valor,
                            "serie": nota.get("serie", ""),
                            "cliente_nome": nota.get("contato", {}).get("nome", "") if isinstance(nota.get("contato"), dict) else ""
                        }
                        
                        todas_notas.append(nota_processada)
                        notas_processadas_pagina += 1
                        
                    except Exception:
                        continue
                
                print(f"📊 Página {pagina}: {notas_processadas_pagina} notas processadas")
                
                # Verificar se há mais páginas
                if len(notas) < 100:
                    print("📭 Última página alcançada")
                    break
                
                pagina += 1
                time.sleep(1)  # Rate limiting entre páginas
                
            except requests.exceptions.RequestException as e:
                print(f"❌ Erro de conexão na página {pagina}: {e}")
                break
            except Exception as e:
                print(f"❌ Erro inesperado na página {pagina}: {e}")
                break
        
        # Salvar notas no arquivo local
        with open(NOTAS_JSON_PATH, 'w', encoding='utf-8') as f:
            json.dump(todas_notas, f, ensure_ascii=False, indent=2)
        
        notas_emitidas = todas_notas
        ultima_atualizacao_notas = datetime.now()
        
        print(f"✅ Dados de notas fiscais atualizados. Total de notas: {len(notas_emitidas)}")
        
        # Estatísticas finais
        if todas_notas:
            valor_total = sum(nota["valorNota"] for nota in todas_notas)
            print(f"💰 Valor total das notas: R$ {valor_total:,.2f}")
            
    except Exception as e:
        print(f"❌ Erro geral ao buscar notas: {str(e)}")
        import traceback
        traceback.print_exc()
    finally:
        atualizando_notas = False

def atualizar_todos_dados():
    """Atualiza tanto pedidos quanto notas fiscais"""
    global atualizando_dados
    
    if atualizando_dados:
        return False
    
    atualizando_dados = True
    
    def atualizacao_completa():
        try:
            print("🔄 INICIANDO ATUALIZAÇÃO COMPLETA DOS DADOS...")
            
            # Atualizar pedidos
            print("📦 Atualizando pedidos...")
            baixar_pedidos_bling()
            
            # Atualizar notas fiscais
            print("🧾 Atualizando notas fiscais...")
            baixar_notas_emitidas()
            
            print("✅ ATUALIZAÇÃO COMPLETA CONCLUÍDA!")
            
        except Exception as e:
            print(f"❌ Erro na atualização completa: {e}")
        finally:
            atualizando_dados = False
    
    # Executar em thread separada
    thread = Thread(target=atualizacao_completa)
    thread.start()
    return True

def carregar_notas_locais():
    """Carrega as notas fiscais salvas localmente"""
    global notas_emitidas
    try:
        if os.path.exists(NOTAS_JSON_PATH):
            with open(NOTAS_JSON_PATH, 'r', encoding='utf-8') as f:
                notas_emitidas = json.load(f)
            print(f"📁 Notas carregadas localmente: {len(notas_emitidas)} notas")
            return True
    except Exception as e:
        print(f"Erro ao carregar notas locais: {str(e)}")
    return False

# === FUNÇÕES PARA CONSULTA RÁPIDA DE NOTAS ===
def calcular_faturamento_periodo(data_inicio, data_fim):
    """Calcula faturamento baseado nas notas já baixadas"""
    try:
        # Se não tem notas carregadas, tenta carregar do arquivo
        if not notas_emitidas and not carregar_notas_locais():
            return {"erro": "Dados de notas fiscais não disponíveis. Por favor, atualize os dados."}
        
        # Converter datas para objeto datetime para comparação
        data_inicio_dt = datetime.strptime(data_inicio, "%Y-%m-%d")
        data_fim_dt = datetime.strptime(data_fim, "%Y-%m-%d")
        
        # Filtrar notas pelo período
        notas_periodo = []
        for nota in notas_emitidas:
            try:
                data_emissao = datetime.strptime(nota["dataEmissao"][:10], "%Y-%m-%d")
                if data_inicio_dt <= data_emissao <= data_fim_dt:
                    notas_periodo.append(nota)
            except (ValueError, KeyError):
                continue
        
        if not notas_periodo:
            return {"erro": f"Nenhuma nota encontrada no período de {data_inicio} a {data_fim}"}
        
        # Calcular totais
        valor_total = sum(nota["valorNota"] for nota in notas_periodo)
        notas_autorizadas = [n for n in notas_periodo if n.get("situacao", "").lower() in ["autorizada", "emitida", "aprovada"]]
        valor_autorizado = sum(nota["valorNota"] for nota in notas_autorizadas)
        
        return {
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "total_notas": len(notas_periodo),
            "total_notas_autorizadas": len(notas_autorizadas),
            "valor_total": round(valor_total, 2),
            "valor_autorizado": round(valor_autorizado, 2)
        }
        
    except Exception as e:
        return {"erro": f"Erro ao calcular faturamento: {str(e)}"}

def iniciar_atualizacao_dados():
    """Função legada para compatibilidade"""
    return atualizar_todos_dados()

# === FUNÇÕES PARA NOTAS FISCAIS (CONSULTA DIRETA - MANTIDA PARA COMPATIBILIDADE) ===
def buscar_notas_emitidas_corrigido(data_inicio, data_fim):
    """Função mantida para compatibilidade - agora usa dados locais"""
    return calcular_faturamento_periodo(data_inicio, data_fim)

def calcular_valor_notas_emitidas(data_inicio, data_fim):
    """Função mantida para compatibilidade"""
    return calcular_faturamento_periodo(data_inicio, data_fim)

def extrair_data_pergunta(pergunta):
    """Extrai a data ou período da pergunta"""
    pergunta_lower = pergunta.lower()
    
    # Padrões para detectar datas
    padrao_data = r'(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})'
    padrao_dia = r'dia\s+(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})'
    padrao_mes = r'm[eê]s\s+de\s+(\w+)\s+de\s+(\d{4})'
    padrao_mes_numerico = r'm[eê]s\s+(\d{1,2})[/-](\d{4})'
    
    # Verificar se é um mês por extenso
    match_mes_extenso = re.search(padrao_mes, pergunta_lower)
    if match_mes_extenso:
        mes_extenso, ano = match_mes_extenso.groups()
        
        meses = {
            'janeiro': 1, 'fevereiro': 2, 'março': 3, 'abril': 4,
            'maio': 5, 'junho': 6, 'julho': 7, 'agosto': 8,
            'setembro': 9, 'outubro': 10, 'novembro': 11, 'dezembro': 12
        }
        
        mes_numero = meses.get(mes_extenso.lower())
        if mes_numero:
            data_inicio = f"{ano}-{mes_numero:02d}-01"
            
            if mes_numero == 12:
                data_fim = f"{int(ano)+1}-01-01"
            else:
                data_fim = f"{ano}-{mes_numero+1:02d}-01"
            
            data_fim_dt = datetime.strptime(data_fim, "%Y-%m-%d") - timedelta(days=1)
            data_fim = data_fim_dt.strftime("%Y-%m-%d")
            
            return data_inicio, data_fim
    
    # Verificar se é um mês numérico
    match_mes_numerico = re.search(padrao_mes_numerico, pergunta_lower)
    if match_mes_numerico:
        mes, ano = match_mes_numerico.groups()
        data_inicio = f"{ano}-{mes.zfill(2)}-01"
        
        if int(mes) == 12:
            data_fim = f"{int(ano)+1}-01-01"
        else:
            data_fim = f"{ano}-{int(mes)+1:02d}-01"
        
        data_fim_dt = datetime.strptime(data_fim, "%Y-%m-%d") - timedelta(days=1)
        data_fim = data_fim_dt.strftime("%Y-%m-%d")
        
        return data_inicio, data_fim
    
    # Verificar se é um dia específico
    match_dia = re.search(padrao_dia, pergunta_lower)
    if match_dia:
        dia, mes, ano = match_dia.groups()
        if len(ano) == 2:
            ano = "20" + ano
        data_str = f"{ano}-{mes.zfill(2)}-{dia.zfill(2)}"
        return data_str, data_str
    
    # Verificar se é uma data específica
    match_data = re.search(padrao_data, pergunta_lower)
    if match_data:
        dia, mes, ano = match_data.groups()
        if len(ano) == 2:
            ano = "20" + ano
        data_str = f"{ano}-{mes.zfill(2)}-{dia.zfill(2)}"
        return data_str, data_str
    
    # Se não especificou data, usar o mês atual
    hoje = datetime.now()
    data_inicio = hoje.replace(day=1).strftime("%Y-%m-%d")
    data_fim = hoje.strftime("%Y-%m-%d")
    
    return data_inicio, data_fim

# === FUNÇÕES DE ANÁLISE DE PEDIDOS ===
def carregar_pedidos_locais():
    global pedidos
    try:
        if os.path.exists(PEDIDOS_JSON_PATH):
            with open(PEDIDOS_JSON_PATH, 'r', encoding='utf-8') as f:
                pedidos = json.load(f)
            return True
    except Exception as e:
        print(f"Erro ao carregar pedidos locais: {str(e)}")
    return False

def calcular_valor_bruto_pedidos_por_data(data_str):
    """Calcula valor bruto dos pedidos em uma data específica"""
    try:
        if not pedidos and not carregar_pedidos_locais():
            return {"erro": "Dados não disponíveis. Por favor, atualize os dados."}
        
        data_filtro = datetime.strptime(data_str, "%d/%m/%Y").date()
        total = 0
        count = 0
        
        for pedido in pedidos:
            if 'data' in pedido and pedido['data']:
                try:
                    pedido_data = datetime.strptime(pedido['data'], "%Y-%m-%d").date()
                    if pedido_data == data_filtro:
                        total += float(pedido.get('total', 0))
                        count += 1
                except ValueError:
                    continue
                
        return {
            "data": data_str,
            "total_pedidos": count,
            "valor_bruto": round(total, 2)
        }
    except Exception as e:
        return {"erro": f"Erro ao processar data: {str(e)}"}

def calcular_valor_bruto_pedidos_mensal(mes, ano):
    """Calcula valor bruto dos pedidos em um mês específico"""
    try:
        if not pedidos and not carregar_pedidos_locais():
            return {"erro": "Dados não disponíveis. Por favor, atualize os dados."}
        
        # Definir período do mês
        data_inicio = f"{ano}-{mes:02d}-01"
        
        if mes == 12:
            data_fim = f"{int(ano)+1}-01-01"
        else:
            data_fim = f"{ano}-{int(mes)+1:02d}-01"
        
        data_fim_dt = datetime.strptime(data_fim, "%Y-%m-%d") - timedelta(days=1)
        data_fim = data_fim_dt.strftime("%Y-%m-%d")
        
        total = 0
        count = 0
        
        for pedido in pedidos:
            if 'data' in pedido and pedido['data']:
                try:
                    pedido_data = datetime.strptime(pedido['data'], "%Y-%m-%d").date()
                    data_inicio_dt = datetime.strptime(data_inicio, "%Y-%m-%d").date()
                    data_fim_dt = datetime.strptime(data_fim, "%Y-%m-%d").date()
                    
                    if data_inicio_dt <= pedido_data <= data_fim_dt:
                        total += float(pedido.get('total', 0))
                        count += 1
                except ValueError:
                    continue
                
        return {
            "mes": mes,
            "ano": ano,
            "total_pedidos": count,
            "valor_bruto": round(total, 2),
            "periodo": f"{mes:02d}/{ano}"
        }
    except Exception as e:
        return {"erro": f"Erro ao processar valor bruto mensal: {str(e)}"}

# === IA SETUP ===
prompt = PromptTemplate(
    input_variables=["history", "input"],
    template="""
Você é uma inteligência artificial especialista em análise de dados de pedidos de vendas do Bling.
Sempre responda em português, de forma clara e objetiva.

Quando perguntarem sobre faturamento ou pedidos:
1. Se os dados estiverem desatualizados (última atualização há mais de 1 hora), avise que irá atualizar
2. Se estiver atualizando no momento, informe que está processando
3. Se os dados estiverem atualizados, responda com as informações

Para outras perguntas que não sejam sobre dados do Bling, responda normalmente como um assistente útil.

Para atualizar os dados, o usuário deve dizer "Atualizar dados" ou similar.

Histórico da conversa:
{history}

Usuário: {input}
IA:"""
)

llm = ChatGoogleGenerativeAI(
    model=MODEL_NAME,
    api_key=API_KEY,
    temperature=0.3,
    max_output_tokens=512,
)

memory = ConversationBufferMemory(return_messages=True)
conversation = ConversationChain(
    llm=llm,
    memory=memory,
    prompt=prompt,
    verbose=True
)

# === ROTAS ===
@app.route('/')
def home():
    return redirect(url_for('login'))

@app.route('/login', methods=['GET', 'POST'])
def login():
    error = None
    if request.method == 'POST':
        username = request.form['username']
        password = request.form['password']
        if username == 'admin' and password == '221205':
            return redirect(url_for('menu'))
        else:
            error = "Login inválido"
    return render_template('login.html', error=error)

@app.route('/menu')
def menu():
    return render_template('menu.html')

@app.route('/atualizar-dados')
def atualizar_dados():
    if atualizar_todos_dados():
        return jsonify({"status": "Atualização completa iniciada"})
    return jsonify({"status": "Já está atualizando"})

@app.route('/status-atualizacao')
def status_atualizacao():
    return jsonify({
        "atualizando": atualizando_dados,
        "ultima_atualizacao": ultima_atualizacao.strftime("%d/%m/%Y %H:%M:%S") if ultima_atualizacao else None,
        "ultima_atualizacao_notas": ultima_atualizacao_notas.strftime("%d/%m/%Y %H:%M:%S") if ultima_atualizacao_notas else None,
        "total_pedidos": len(pedidos),
        "total_notas": len(notas_emitidas)
    })

@app.route('/ia/perguntar', methods=['POST'])
def perguntar():
    data = request.get_json()
    pergunta = data.get("pergunta", "").strip()
    if not pergunta:
        return jsonify({"erro": "Pergunta não fornecida"}), 400
    
    try:
        # Solicitação explícita para atualizar dados
        if any(palavra in pergunta.lower() for palavra in ["atualizar", "baixar", "sincronizar", "atualiza", "baixa"]):
            if atualizar_todos_dados():
                resposta = "🔄 Estou atualizando TODOS os dados agora (pedidos e notas fiscais). Esta operação pode levar alguns minutos. Por favor, aguarde e pergunte novamente em 2-3 minutos."
            else:
                resposta = "⏳ Os dados já estão sendo atualizados no momento. Por favor, aguarde a conclusão."
            return jsonify({"resposta": resposta})
        
        # Está atualizando dados
        if atualizando_dados:
            return jsonify({"resposta": "⏳ Ainda estou atualizando os dados. Por favor, aguarde a conclusão (2-3 minutos) e pergunte novamente."})
        
        pergunta_lower = pergunta.lower()
        
        # PERGUNTA SOBRE FATURAMENTO (NOTAS EMITIDAS)
        if any(palavra in pergunta_lower for palavra in ["faturamento", "faturou", "faturado", "notas emitidas"]):
            data_inicio, data_fim = extrair_data_pergunta(pergunta)
            
            resultado = calcular_faturamento_periodo(data_inicio, data_fim)
            if "erro" in resultado:
                if "não disponíveis" in resultado["erro"]:
                    resposta = f"📊 {resultado['erro']} Por favor, use o comando 'Atualizar dados' primeiro."
                else:
                    resposta = f"📊 {resultado['erro']}"
            else:
                data_inicio_fmt = datetime.strptime(data_inicio, "%Y-%m-%d").strftime("%d/%m/%Y")
                data_fim_fmt = datetime.strptime(data_fim, "%Y-%m-%d").strftime("%d/%m/%Y")
                
                if data_inicio == data_fim:
                    periodo = f"dia {data_inicio_fmt}"
                else:
                    periodo = f"período de {data_inicio_fmt} a {data_fim_fmt}"
                
                resposta = (
                    f"💰 FATURAMENTO (Notas Emitidas) no {periodo}:\n"
                    f"• Notas fiscais emitidas: {resultado['total_notas']}\n"
                    f"• Notas autorizadas: {resultado['total_notas_autorizadas']}\n"
                    f"• Valor faturado: R$ {resultado['valor_total']:,.2f}\n"
                    f"• Valor autorizado: R$ {resultado['valor_autorizado']:,.2f}"
                )
                
                # Adicionar informação sobre atualização
                if ultima_atualizacao_notas:
                    tempo_atras = datetime.now() - ultima_atualizacao_notas
                    if tempo_atras.total_seconds() > 3600:  # Mais de 1 hora
                        resposta += f"\n\n⚠️ Dados atualizados há {int(tempo_atras.total_seconds() / 3600)} horas. Use 'Atualizar dados' para dados mais recentes."
                
            return jsonify({"resposta": resposta})
        
        # PERGUNTA SOBRE VALOR BRUTO (PEDIDOS)
        if "valor bruto" in pergunta_lower and ("clic" in pergunta_lower or "mês" in pergunta_lower or "mes" in pergunta_lower):
            # Verificar se é uma pergunta sobre mês específico
            palavras = pergunta_lower.split()
            
            # Padrão para detectar "mês de [mes] de [ano]"
            padrao_mes_extenso = r'm[eê]s\s+de\s+(\w+)\s+de\s+(\d{4})'
            match_mes_extenso = re.search(padrao_mes_extenso, pergunta_lower)
            
            if match_mes_extenso:
                mes_extenso, ano = match_mes_extenso.groups()
                
                meses = {
                    'janeiro': 1, 'fevereiro': 2, 'março': 3, 'abril': 4,
                    'maio': 5, 'junho': 6, 'junho': 6, 'julho': 7, 'agosto': 8,
                    'setembro': 9, 'outubro': 10, 'novembro': 11, 'dezembro': 12
                }
                
                mes_numero = meses.get(mes_extenso.lower())
                if mes_numero:
                    resultado = calcular_valor_bruto_pedidos_mensal(mes_numero, ano)
                    if "erro" in resultado:
                        resposta = f"Não consegui calcular o valor bruto: {resultado['erro']}"
                    else:
                        nome_mes = mes_extenso.capitalize()
                        resposta = (
                            f"📦 VALOR BRUTO (Pedidos) no mês de {nome_mes} de {ano}:\n"
                            f"• Total de pedidos: {resultado['total_pedidos']}\n"
                            f"• Valor bruto: R$ {resultado['valor_bruto']:,.2f}"
                        )
                    return jsonify({"resposta": resposta})
            
            # Padrão para detectar "mês [numero]/[ano]"
            padrao_mes_numerico = r'm[eê]s\s+(\d{1,2})[/-](\d{4})'
            match_mes_numerico = re.search(padrao_mes_numerico, pergunta_lower)
            
            if match_mes_numerico:
                mes, ano = match_mes_numerico.groups()
                resultado = calcular_valor_bruto_pedidos_mensal(int(mes), ano)
                if "erro" in resultado:
                    resposta = f"Não consegui calcular o valor bruto: {resultado['erro']}"
                else:
                    meses_nomes = [
                        'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
                        'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro'
                    ]
                    nome_mes = meses_nomes[int(mes)-1]
                    resposta = (
                        f"📦 VALOR BRUTO (Pedidos) no mês de {nome_mes} de {ano}:\n"
                        f"• Total de pedidos: {resultado['total_pedidos']}\n"
                        f"• Valor bruto: R$ {resultado['valor_bruto']:,.2f}"
                    )
                return jsonify({"resposta": resposta})
            
            # Se não encontrou padrão de mês, verificar se é um dia específico
            palavras = pergunta_lower.split()
            data_str = None
            for i, palavra in enumerate(palavras):
                if palavra == "dia" and i + 1 < len(palavras):
                    data_str = palavras[i+1]
                    break
            
            if data_str:
                resultado = calcular_valor_bruto_pedidos_por_data(data_str)
                if "erro" in resultado:
                    resposta = f"Não consegui calcular: {resultado['erro']}"
                else:
                    resposta = (
                        f"📦 VALOR BRUTO (Pedidos) no dia {data_str}:\n"
                        f"• Total de pedidos: {resultado['total_pedidos']}\n"
                        f"• Valor bruto: R$ {resultado['valor_bruto']:,.2f}"
                    )
                return jsonify({"resposta": resposta})
            else:
                return jsonify({"resposta": "Por favor, especifique o período (ex: 'mês de setembro de 2025' ou 'dia 15/10/2024')"})
        
        # PARA OUTRAS PERGUNTAS, USA GOOGLE GEMINI
        resposta = conversation.run(pergunta)
        return jsonify({"resposta": resposta})
    
    except Exception as e:
        return jsonify({"erro": str(e)}), 500

@app.route('/vencidos')
def vencidos():
    return render_template('dashboard.html')

@app.route('/controladoria')
def controladoria():
    return render_template('controladoria.html')

@app.route('/relatorio')
def relatorio():
    return render_template('relatorio.html')

@app.route('/lancamento')
def lancamento():
    return render_template('lancamento.html')


if __name__ == '__main__':
    # Carrega dados locais ao iniciar para consultas rápidas
    carregar_pedidos_locais()
    carregar_notas_locais()
    port = int(os.environ.get("PORT", 1500))
    app.run(debug=True, host='0.0.0.0', port=port)