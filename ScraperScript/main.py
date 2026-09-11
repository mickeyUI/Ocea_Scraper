from fastapi import FastAPI
from pydantic import BaseModel
from anyio import open_file
import os
import json
from Scrapper import scraper, report_tg
from Process import Process
from firebase_client import getTodaysPosts
from fastapi.middleware.cors import CORSMiddleware
from datetime import datetime, timezone

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

JSON_FILE_PATH = "./unprocessed.json"


class UnprocessedData(BaseModel):
    id: int
    content: str
    language: str = None
    image: str = None
    source: str
    scrapedAt: str = None
    PostedAt: str = None

class LstOfUnprocessedData(BaseModel):
    queued : list[UnprocessedData]

# Start scrapping
@app.put("/startScrapping")
async def Start():
    try:
        await scraper()
    except Exception as e:
        print(f"trouble scrapping {str(e)}")
    return "sucess"
    # retrun someting when the scrapping ends

# for accessing and updating unprocessed data
@app.get("/getUnprocessed")
async def GetUnprocessed():
    async with await open_file(JSON_FILE_PATH, mode="r") as f:
        content = await f.read()
        stringified = json.loads(content)
    return stringified

@app.put("/editUnprocessed")
async def EditUnprocessed(data: UnprocessedData):
    # 1. Read existing data
    async with await open_file(JSON_FILE_PATH, mode="r") as f:
        content = await f.read()
        current_data = json.loads(content)
    
    for unprocessed in current_data:
        if unprocessed["id"] == data.id:
            unprocessed.update({
                "id": data.id,
                "content": data.content,
                "image": data.image,
                "source": data.source})
    # 3. Write back to disk
    async with await open_file(JSON_FILE_PATH, mode="w") as f:
        await f.write(json.dumps(current_data, indent=4, ensure_ascii=False))
        
    return {"status": "success", "updated_data": current_data}

@app.delete("/clearUnprocessed")
async def ClearUnprocessed():
    async with await open_file( JSON_FILE_PATH, mode="w") as f:
        await f.write(json.dumps([]))
    return "cleared"

@app.post("/process")
async def ProcessAndPost(data: LstOfUnprocessedData):
    lstOfProcessed = []
    for prePost in data.queued:
        try:
            await Process(prePost)
            lstOfProcessed.append(prePost.id)
        except Exception as e:
            print(f"failed posting {str(e)}")
            await report_tg(f"""Crash Report:
                      {str(e)}""")
    return lstOfProcessed

@app.get("/getProcessed")
async def getProcessed():
    Processed =  getTodaysPosts()
    return Processed