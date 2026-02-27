#!/usr/bin/env python3
"""
改进的Unity TTS接口服务 - 直接返回音频二进制数据
提供HTTP API供Unity调用，实现文字转语音功能
不在服务器上存储音频文件，直接流送给客户端
"""
import asyncio
import json
import logging
import os
import subprocess
import tempfile
import uuid
from pathlib import Path
from io import BytesIO
from typing import Dict, Optional, Tuple
import sys

# 添加项目路径
sys.path.append(str(Path(__file__).parent))

from examples.volcengine.bidirection import VoiceType, VOICE_CONFIGS

try:
    from fastapi import FastAPI, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import Response
    from pydantic import BaseModel
    import uvicorn
except ImportError:
    print("请安装FastAPI和Uvicorn: pip install fastapi uvicorn[standard]")
    sys.exit(1)

# 配置日志
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

class SynthesizeRequest(BaseModel):
    text: str
    voice_type: str = "saturn_zh_female_keainvsheng_tob"
    encoding: str = "mp3"

class UnityTTSService:
    def __init__(self):
        self.temp_dir = Path(tempfile.gettempdir()) / "unity_tts"
        self.temp_dir.mkdir(exist_ok=True)

    def get_available_voices(self) -> Dict:
        """获取可用的语音类型"""
        voices = {}
        for voice_type, config in VOICE_CONFIGS.items():
            voices[voice_type] = {
                "id": voice_type,
                "name": config.description,
                "description": config.characteristic
            }
        return voices

    async def synthesize_speech(self, text: str, voice_type: str, encoding: str = "mp3") -> Optional[bytes]:
        """
        合成语音并返回音频二进制数据

        Args:
            text: 要合成的文本
            voice_type: 语音类型
            encoding: 音频格式（mp3、wav等）

        Returns:
            音频文件的二进制数据，如果失败返回None
        """
        if voice_type not in VOICE_CONFIGS:
            raise ValueError(f"不支持的语音类型: {voice_type}")

        # 生成唯一的临时文件名
        temp_file_id = str(uuid.uuid4())
        output_file = self.temp_dir / f"{temp_file_id}.{encoding}"

        # 创建临时文本文件来保存要合成的文本（避免命令行编码问题）
        text_file = self.temp_dir / f"text_{temp_file_id}.txt"
        try:
            with open(text_file, 'w', encoding='utf-8') as f:
                f.write(text)
            logger.info(f"文本已保存到临时文件: {text_file}, 长度: {len(text)} 字符")
        except Exception as e:
            logger.error(f"保存文本文件失败: {e}")
            return None

        # 构建命令 - 通过文件而不是命令行参数传递文本
        cmd = [
            sys.executable,  # 自动找到当前 Python 路径
            str(Path(__file__).parent / "examples/volcengine/bidirection.py"),
            "--text-file", str(text_file),
            "--voice_type", voice_type,
            "--encoding", encoding
        ]

        try:
            # 执行语音合成
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=False,  # 改为二进制模式接收输出
                timeout=30,
                cwd=str(self.temp_dir)
            )

            if result.returncode == 0:
                # 查找生成的音频文件
                generated_files = list(self.temp_dir.glob(f"{voice_type}_session_*.{encoding}"))
                if generated_files:
                    generated_file = generated_files[0]

                    # 读取音频文件内容
                    with open(generated_file, 'rb') as f:
                        audio_data = f.read()

                    # 清理临时文件
                    try:
                        generated_file.unlink()
                        text_file.unlink()  # 也删除临时文本文件
                    except:
                        pass

                    logger.info(f"语音合成成功: {len(audio_data)} 字节")
                    return audio_data
                else:
                    logger.error("未找到生成的音频文件")
                    # 清理临时文本文件
                    try:
                        text_file.unlink()
                    except:
                        pass
                    return None
            else:
                logger.error(f"语音合成失败: {result.stderr}")
                # 清理临时文本文件
                try:
                    text_file.unlink()
                except:
                    pass
                return None

        except subprocess.TimeoutExpired:
            logger.error("语音合成超时")
            return None
        except Exception as e:
            logger.error(f"语音合成异常: {e}")
            return None

# 创建服务实例
tts_service = UnityTTSService()

@app.get('/api/voices')
def get_voices():
    """获取可用的语音类型"""
    try:
        voices = tts_service.get_available_voices()
        return {
            "success": True,
            "data": voices
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post('/api/synthesize')
async def synthesize(body: SynthesizeRequest):
    """
    合成语音API - 直接返回音频二进制数据

    请求格式：
    {
        "text": "要合成的文本",
        "voice_type": "语音类型",
        "encoding": "mp3"
    }

    响应格式：
    - 成功：返回音频二进制数据（Content-Type: audio/mpeg）
    - 失败：返回JSON错误信息
    """
    text = body.text.strip()
    voice_type = body.voice_type
    encoding = body.encoding

    logger.info(f"收到合成请求: text='{text}', voice_type='{voice_type}', encoding='{encoding}'")

    if not text:
        raise HTTPException(status_code=400, detail="文本不能为空")

    if len(text) > 1000:
        raise HTTPException(status_code=400, detail="文本长度不能超过1000字符")

    audio_data = await tts_service.synthesize_speech(text, voice_type, encoding)

    if audio_data:
        mime_type = 'audio/mpeg' if encoding.lower() == 'mp3' else f'audio/{encoding.lower()}'
        logger.info(f"成功返回音频数据: {len(audio_data)} 字节")
        return Response(content=audio_data, media_type=mime_type)
    else:
        raise HTTPException(status_code=500, detail="语音合成失败")

@app.get('/api/health')
def health_check():
    """健康检查"""
    return {
        "success": True,
        "message": "Unity TTS服务运行正常",
        "version": "2.0.0",
        "mode": "direct_stream"  # 标示使用直接流媒体模式
    }

if __name__ == '__main__':
    print("🎵 Unity TTS接口服务启动中...")
    print("📡 API端点:")
    print("  GET  /api/voices     - 获取可用语音类型")
    print("  POST /api/synthesize - 合成语音（直接返回音频数据）")
    print("  GET  /api/health     - 健康检查")
    print("\n🌐 服务地址: http://localhost:5001")
    print("📖 API文档: http://localhost:5001/docs")
    print("⚡ 模式: 直接音频流（无文件存储）")

    uvicorn.run(app, host='0.0.0.0', port=5001)
