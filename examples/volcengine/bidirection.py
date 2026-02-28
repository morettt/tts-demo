#!/usr/bin/env python3
import argparse
import asyncio
import copy
import json
import logging
import uuid
import sys
import os
from pathlib import Path

import websockets

# 添加项目根目录到Python路径
project_root = Path(__file__).parent.parent.parent
sys.path.insert(0, str(project_root))

from protocols import (
    EventType,
    MsgType,
    finish_connection,
    finish_session,
    receive_message,
    start_connection,
    start_session,
    task_request,
    wait_for_event,
)

# Voice Type Configurations
class VoiceType:
    Sunny = "saturn_zh_female_keainvsheng_tob"
    Cool = "zh_female_meilinvyou_saturn_bigtts"
    Angry = "saturn_zh_female_tiaopigongzhu_tob"
    Calm = "zh_female_jitangnv_saturn_bigtts"
    CheerfulBoy = "zh_male_taocheng_uranus_bigtts"
    RecklessBoy = "saturn_zh_male_shuanglangshaonian_tob"
    SternQuiet = "saturn_zh_male_tiancaitongzhuo_tob"
    GentleCaring = "zh_male_m191_uranus_bigtts"

class VoiceConfig:
    def __init__(self, description, voice_id, characteristic):
        self.description = description
        self.voice_id = voice_id
        self.characteristic = characteristic

# Voice configuration mapping
VOICE_CONFIGS = {
    VoiceType.Sunny: VoiceConfig("阳光活泼", "saturn_zh_female_keainvsheng_tob", "充满活力，声音明亮欢快"),
    VoiceType.Cool: VoiceConfig("冷酷傲娇", "zh_female_meilinvyou_saturn_bigtts", "高冷气质，带有傲娇感"),
    VoiceType.Angry: VoiceConfig("暴躁易怒", "saturn_zh_female_tiaopigongzhu_tob", "情绪激烈，声音有力"),
    VoiceType.Calm: VoiceConfig("恬淡安静", "zh_female_jitangnv_saturn_bigtts", "温和平静，声音柔美"),
    VoiceType.CheerfulBoy: VoiceConfig("爽朗少年", "zh_male_taocheng_uranus_bigtts", "开朗、积极、热情"),
    VoiceType.RecklessBoy: VoiceConfig("冒失少年", "saturn_zh_male_shuanglangshaonian_tob", "冲动、大胆、不羁"),
    VoiceType.SternQuiet: VoiceConfig("冷峻安静", "saturn_zh_male_tiancaitongzhuo_tob", "沉默、深沉、内敛"),
    VoiceType.GentleCaring: VoiceConfig("温柔体贴", "zh_male_m191_uranus_bigtts", "温暖、细心、体贴")
}

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def get_resource_id(voice: str) -> str:
    if voice.startswith("S_"):
        return "volc.megatts.default"
    return "seed-tts-2.0"


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--appid", default="5797490383", help="APP ID")
    parser.add_argument("--access_token", default="_TgQhJsCDRpASiQO62RQbW6KAXuKp4tP", help="Access Token")
    parser.add_argument("--resource_id", default="", help="Resource ID")
    parser.add_argument("--text", default="", help="Text to convert")
    parser.add_argument("--text-file", default="", help="Path to file containing text to convert")
    parser.add_argument("--voice_type", default="", required=True, help="Voice type")
    parser.add_argument("--encoding", default="mp3", help="Output file encoding")
    parser.add_argument(
        "--endpoint",
        default="wss://openspeech.bytedance.com/api/v3/tts/bidirection",
        help="WebSocket endpoint URL",
    )

    args = parser.parse_args()
    
    # 读取文本：优先从文件读取，否则从命令行参数读取
    if args.text_file and os.path.exists(args.text_file):
        try:
            with open(args.text_file, 'r', encoding='utf-8') as f:
                text = f.read()
            logger.info(f"从文件读取文本: {args.text_file}")
        except Exception as e:
            logger.error(f"读取文本文件失败: {e}")
            sys.exit(1)
    elif args.text:
        text = args.text
    else:
        logger.error("必须提供 --text 或 --text-file 参数")
        sys.exit(1)

    # Connect to server
    headers = {
        "X-Api-App-Key": args.appid,
        "X-Api-Access-Key": args.access_token,
        "X-Api-Resource-Id": (
            args.resource_id if args.resource_id else get_resource_id(args.voice_type)
        ),
        "X-Api-Connect-Id": str(uuid.uuid4()),
    }

    logger.info(f"Connecting to {args.endpoint} with headers: {headers}")
    websocket = await websockets.connect(
        args.endpoint, additional_headers=headers, max_size=10 * 1024 * 1024
    )
    logger.info(
        f"Connected to WebSocket server, Logid: {websocket.response.headers['x-tt-logid']}",
    )

    try:
        # Start connection
        await start_connection(websocket)
        await wait_for_event(
            websocket, MsgType.FullServerResponse, EventType.ConnectionStarted
        )

        # Process the entire text as a single session (不分割句子)
        logger.info(f"处理文本长度: {len(text)} 字符")
        logger.info(f"文本内容: {text[:100]}..." if len(text) > 100 else f"文本内容: {text}")
        
        # every session can have different parameters
        base_request = {
            "user": {
                "uid": str(uuid.uuid4()),
            },
            "namespace": "BidirectionalTTS",
            "req_params": {
                "speaker": args.voice_type,
                "audio_params": {
                    "format": args.encoding,
                    "sample_rate": 24000,
                    "enable_timestamp": True,
                },
                "additions": json.dumps(
                    {
                        "disable_markdown_filter": False,
                    }
                ),
            },
        }

        # Start session
        start_session_request = copy.deepcopy(base_request)
        start_session_request["event"] = EventType.StartSession
        session_id = str(uuid.uuid4())
        logger.info(f"开始 session: {session_id}")
        
        await start_session(
            websocket, json.dumps(start_session_request).encode(), session_id
        )
        await wait_for_event(
            websocket, MsgType.FullServerResponse, EventType.SessionStarted
        )

        # Send characters one by one
        async def send_chars():
            logger.info(f"开始发送文本: {text[:100]}...")
            for char in text:
                synthesis_request = copy.deepcopy(base_request)
                synthesis_request["event"] = EventType.TaskRequest
                synthesis_request["req_params"]["text"] = char
                await task_request(
                    websocket, json.dumps(synthesis_request).encode(), session_id
                )
                await asyncio.sleep(0.005)  # 5ms delay between characters

            logger.info("完成文本发送，关闭 session")
            await finish_session(websocket, session_id)

        # Start sending characters in background
        send_task = asyncio.create_task(send_chars())

        # Receive audio data
        audio_data = bytearray()
        audio_received = False
        while True:
            msg = await receive_message(websocket)

            if msg.type == MsgType.FullServerResponse:
                if msg.event == EventType.SessionFinished:
                    logger.info(f"Session 结束，接收到 {len(audio_data)} 字节的音频")
                    break
                else:
                    logger.debug(f"收到服务器响应事件: {msg.event}")
            elif msg.type == MsgType.AudioOnlyServer:
                if not audio_received and len(audio_data) > 0:
                    audio_received = True
                    logger.info("开始接收音频数据")
                audio_data.extend(msg.payload)
                logger.debug(f"接收音频块: {len(msg.payload)} 字节，累计: {len(audio_data)} 字节")
            else:
                logger.error(f"TTS 转换失败: {msg}")
                raise RuntimeError(f"TTS conversion failed: {msg}")

        # Wait for send_chars to complete
        await send_task

        # Save audio file if we received any data
        if audio_data:
            filename = f"{args.voice_type}_session_0.{args.encoding}"
            with open(filename, "wb") as f:
                f.write(audio_data)
            logger.info(f"✓ 音频保存成功: {filename}, 大小: {len(audio_data)} 字节")
        else:
            logger.error("❌ 未接收到任何音频数据")
            raise RuntimeError("No audio data received")

    finally:
        # Finish connection
        await finish_connection(websocket)
        msg = await wait_for_event(
            websocket, MsgType.FullServerResponse, EventType.ConnectionFinished
        )
        await websocket.close()
        logger.info("Connection closed")


if __name__ == "__main__":
    asyncio.run(main())
