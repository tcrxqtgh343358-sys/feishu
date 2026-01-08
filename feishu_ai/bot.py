# feishu_invoice_final.py - 完整版（修复手动输入分类问题）
import os
import sys
import time
import json
import base64
import re
import hashlib
import hmac
import requests
from datetime import datetime
from PIL import Image, ImageEnhance

# ==================== 配置 ====================
class Config:
    # 飞书配置（不用改）
    FEISHU_APP_ID = "cli_a9d77584127a9cb1"
    FEISHU_APP_SECRET = "7te3QMjCScekgGBbaKKfNghoAJFw3okS"
    FEISHU_APP_TOKEN = "E9Xtb4UCLaBvR1shoqGcm87LnJh"
    FEISHU_TABLE_ID = "tblwDcB1YQoQm0p5"
    
    # 腾讯云OCR配置（⚠️这里填你的真实密钥！）
    TENCENT_SECRET_ID = "AKIDV7YohU8brQr8JME2c0B9wa3QdeR1OaZK"  # ⭐ 填你的SecretId
    TENCENT_SECRET_KEY = "rfR5XqxrY2KPHwOc3d8UnwtgKo7HI6kB"     # ⭐ 填你的SecretKey
    TENCENT_REGION = "ap-beijing"
    
    # 系统配置（不用改）
    DEBUG_MODE = True
    MAX_IMAGE_SIZE = 2000

# ==================== 发票解析器（核心） ====================
class InvoiceParser:
    """全能发票解析器 - 汽车票+增值税发票都能识别"""
    
    def __init__(self, debug=False):
        self.DEBUG = debug
    
    def parse(self, ocr_text):
        """解析发票文本"""
        if self.DEBUG:
            print("\n📝 解析发票内容...")
        
        # 清理文本
        text = self._clean_text(ocr_text)
        
        # 判断发票类型
        if self._is_bus_ticket(text):
            result = self._parse_bus_ticket(text)
            result["source"] = "汽车票OCR"
        elif self._is_vat_invoice(text):
            result = self._parse_vat_invoice(text)
            result["source"] = "增值税发票OCR"
        else:
            result = self._parse_general(text)
            result["source"] = "通用发票OCR"
        
        if self.DEBUG:
            print(f"📄 识别为: {result['source']}")
        
        return result
    
    def _clean_text(self, text):
        """清理文本"""
        text = text.replace('：', ':').replace('，', ',').replace('。', '.')
        text = re.sub(r'\s+', ' ', text)
        return text.strip()
    
    def _is_bus_ticket(self, text):
        """判断是否是汽车票"""
        bus_keywords = ["承运人", "始发站", "目的地", "车次", "座号", "公路客", "客票", "票价", "乘车日期"]
        bus_count = sum(1 for keyword in bus_keywords if keyword in text)
        return bus_count >= 2
    
    def _is_vat_invoice(self, text):
        """判断是否是增值税发票"""
        vat_keywords = ["增值税", "发票代码", "发票号码", "校验码", "购买方", "销售方", "纳税人识别号"]
        vat_count = sum(1 for keyword in vat_keywords if keyword in text)
        return vat_count >= 3
    
    def _parse_bus_ticket(self, text):
        """解析汽车票（专门优化）"""
        result = {
            "seller": "汽车客运",
            "amount": "0.00",
            "category": "交通",
        }
        
        if self.DEBUG:
            print("🚌 汽车票解析...")
        
        # 1. 提取路线
        departure = self._extract_pattern(text, r'始发站[:：]?\s*([^\s]{2,10}站?)')
        destination = self._extract_pattern(text, r'目的地[:：]?\s*([^\s]{2,10}站?)')
        
        if departure and destination:
            result["seller"] = f"{departure}至{destination}客运"
            if self.DEBUG:
                print(f"   路线: {departure} → {destination}")
        
        # 2. 提取承运人
        if result["seller"] == "汽车客运":
            carrier = self._extract_pattern(text, r'承运人[:：]?\s*([^\s]{2,15})')
            if carrier:
                result["seller"] = carrier + "运输公司"
        
        # 3. 提取票价
        price = self._extract_pattern(text, r'票价[\(（]?元[\)）]?\s*([\d\.]+)')
        if not price:
            # 查找50.00这样的数字
            numbers = re.findall(r'\b(\d{2,3}\.\d{2})\b', text)
            for num in numbers:
                if 10 <= float(num) <= 1000:
                    price = num
                    break
        
        if price:
            result["amount"] = self._clean_amount(price)
        
        if self.DEBUG:
            print(f"   商家: {result['seller']}")
            print(f"   金额: ¥{result['amount']}")
        
        return result
    
    def _parse_vat_invoice(self, text):
        """解析增值税发票"""
        result = {
            "seller": "未知商家",
            "amount": "0.00",
            "category": "其他",
        }
        
        if self.DEBUG:
            print("🏷️ 增值税发票解析...")
        
        # 1. 提取销售方
        seller = self._extract_pattern(text, r'销售方名称\s*([^\n]{5,40}?)(?=\s*(?:纳税人识别号|$))')
        if seller:
            result["seller"] = re.sub(r'\s+', '', seller)
        else:
            # 备用：提取购买方
            buyer = self._extract_pattern(text, r'购买方名称\s*([^\n]{5,40}?)(?=\s*(?:纳税人识别号|$))')
            if buyer:
                result["seller"] = re.sub(r'\s+', '', buyer)
        
        # 2. 提取金额
        amount = self._extract_pattern(text, r'合计全额小写\s*[:：]?\s*([\d,，]+\.?\d{2})')
        if not amount:
            amount = self._extract_pattern(text, r'¥\s*([\d,，]+\.?\d{2})')
        
        if amount:
            result["amount"] = self._clean_amount(amount)
        
        # 3. 智能分类
        if "酒店" in result["seller"]:
            result["category"] = "差旅"
        elif "餐饮" in text:
            result["category"] = "餐饮"
        else:
            result["category"] = self._auto_classify(result["seller"])
        
        if self.DEBUG:
            print(f"   商家: {result['seller']}")
            print(f"   金额: ¥{result['amount']}")
            print(f"   分类: {result['category']}")
        
        return result
    
    def _parse_general(self, text):
        """通用解析"""
        result = {
            "seller": "未知商家",
            "amount": "0.00",
            "category": "其他",
        }
        
        # 尝试提取商家
        seller = self._extract_pattern(text, r'商户名称[:：]\s*([^\n]+)')
        if not seller:
            seller = self._extract_pattern(text, r'销售方[:：]\s*([^\n]+)')
        if seller:
            result["seller"] = seller
        
        # 尝试提取金额
        amount = self._extract_pattern(text, r'金额[:：]\s*[¥￥]?\s*([\d,，]+\.?\d*)')
        if not amount:
            amount = self._extract_pattern(text, r'合计[:：]\s*[¥￥]?\s*([\d,，]+\.?\d*)')
        if amount:
            result["amount"] = self._clean_amount(amount)
        
        result["category"] = self._auto_classify(result["seller"])
        
        return result
    
    def _extract_pattern(self, text, pattern):
        """提取正则匹配"""
        match = re.search(pattern, text)
        return match.group(1).strip() if match else ""
    
    def _clean_amount(self, amount_str):
        """清理金额"""
        cleaned = re.sub(r'[^\d.\-]', '', amount_str)
        try:
            return f"{float(cleaned):.2f}"
        except:
            return "0.00"
    
    def _auto_classify(self, text):
        """自动分类"""
        if not text:
            return "其他"
        
        text_lower = text.lower()
        
        if any(word in text_lower for word in ["餐饮", "饭店", "餐厅", "咖啡", "烧烤", "火锅", "快餐"]):
            return "餐饮"
        elif any(word in text_lower for word in ["交通", "客运", "车站", "运输", "公交", "地铁", "出租车", "滴滴"]):
            return "交通"
        elif any(word in text_lower for word in ["酒店", "宾馆", "住宿", "旅馆", "客栈"]):
            return "差旅"
        elif any(word in text_lower for word in ["办公", "文具", "打印", "复印", "设备", "电脑"]):
            return "办公"
        elif any(word in text_lower for word in ["采购", "超市", "商场", "便利店", "百货", "市场"]):
            return "采购"
        else:
            return "其他"

# ==================== OCR引擎 ====================
class OCREngine:
    """OCR引擎"""
    
    def __init__(self):
        self.secret_id = Config.TENCENT_SECRET_ID
        self.secret_key = Config.TENCENT_SECRET_KEY
        self.use_real_ocr = bool(self.secret_id and self.secret_key)
        self.parser = InvoiceParser(debug=Config.DEBUG_MODE)
    
    def recognize(self, image_path):
        """识别发票图片"""
        if self.use_real_ocr:
            try:
                text = self._call_tencent_ocr(image_path)
                return self.parser.parse(text)
            except Exception as e:
                if Config.DEBUG_MODE:
                    print(f"⚠️ OCR失败: {e}")
                return self._simulate_ocr(image_path)
        else:
            return self._simulate_ocr(image_path)
    
    def _call_tencent_ocr(self, image_path):
        """调用腾讯云OCR"""
        with open(image_path, 'rb') as f:
            image_data = base64.b64encode(f.read()).decode('utf-8')
        
        payload = json.dumps({
            "ImageBase64": image_data,
            "LanguageType": "zh"
        })
        
        authorization, timestamp = self._generate_signature(payload)
        
        headers = {
            "Authorization": authorization,
            "Content-Type": "application/json; charset=utf-8",
            "Host": "ocr.tencentcloudapi.com",
            "X-TC-Action": "GeneralBasicOCR",
            "X-TC-Version": "2018-11-19",
            "X-TC-Timestamp": str(timestamp),
            "X-TC-Region": Config.TENCENT_REGION,
        }
        
        response = requests.post(
            "https://ocr.tencentcloudapi.com",
            headers=headers,
            data=payload,
            timeout=30
        )
        
        result = response.json()
        
        if "Error" in result.get("Response", {}):
            raise Exception(f"OCR错误: {result['Response']['Error'].get('Message')}")
        
        # 提取文本
        all_text = ""
        for item in result.get("Response", {}).get("TextDetections", []):
            all_text += item.get("DetectedText", "") + "\n"
        
        if Config.DEBUG_MODE:
            print(f"✅ OCR提取 {len(all_text)} 字符")
            if len(all_text) < 500:
                print(f"[调试] 识别文本:\n{all_text}")
        
        return all_text
    
    def _generate_signature(self, payload):
        """生成签名"""
        current_time = int(time.time())
        date = datetime.utcfromtimestamp(current_time).strftime("%Y-%m-%d")
        
        canonical_request = f"POST\n/\n\ncontent-type:application/json; charset=utf-8\nhost:ocr.tencentcloudapi.com\n\ncontent-type;host\n"
        canonical_request += hashlib.sha256(payload.encode()).hexdigest()
        
        credential_scope = f"{date}/ocr/tc3_request"
        hashed_request = hashlib.sha256(canonical_request.encode()).hexdigest()
        
        string_to_sign = f"TC3-HMAC-SHA256\n{current_time}\n{credential_scope}\n{hashed_request}"
        
        def sign(key, msg):
            return hmac.new(key, msg.encode(), hashlib.sha256).digest()
        
        secret_date = sign(("TC3" + self.secret_key).encode(), date)
        secret_service = sign(secret_date, "ocr")
        secret_signing = sign(secret_service, "tc3_request")
        
        signature = hmac.new(secret_signing, string_to_sign.encode(), hashlib.sha256).hexdigest()
        
        authorization = f"TC3-HMAC-SHA256 Credential={self.secret_id}/{credential_scope}, SignedHeaders=content-type;host, Signature={signature}"
        
        return authorization, current_time
    
    def _simulate_ocr(self, image_path):
        """模拟OCR"""
        filename = os.path.basename(image_path).lower()
        
        if any(word in filename for word in ["汽车", "客运", "车票"]):
            return {
                "seller": "扬州至南京客运",
                "amount": "50.00",
                "category": "交通",
                "source": "模拟汽车票"
            }
        elif any(word in filename for word in ["酒店", "宾馆"]):
            return {
                "seller": "某某大酒店",
                "amount": "388.00",
                "category": "差旅",
                "source": "模拟酒店发票"
            }
        elif any(word in filename for word in ["餐饮", "饭店"]):
            return {
                "seller": "某某餐厅",
                "amount": "128.00",
                "category": "餐饮",
                "source": "模拟餐饮发票"
            }
        else:
            return {
                "seller": "通用商家",
                "amount": "100.00",
                "category": "其他",
                "source": "模拟OCR"
            }

# ==================== 飞书客户端 ====================
class FeishuClient:
    """飞书客户端 - 三字段专用"""
    
    def __init__(self):
        self.token = None
        self.token_time = 0
    
    def _get_token(self):
        """获取Token"""
        current_time = time.time()
        
        if self.token and current_time - self.token_time < 6900:
            return self.token
        
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
        data = {
            "app_id": Config.FEISHU_APP_ID,
            "app_secret": Config.FEISHU_APP_SECRET
        }
        
        response = requests.post(url, json=data, timeout=10)
        result = response.json()
        
        if result.get("code") == 0:
            self.token = result["tenant_access_token"]
            self.token_time = current_time
            return self.token
        else:
            raise Exception(f"Token失败: {result.get('msg')}")
    
    def save_invoice(self, invoice_data):
        """保存发票"""
        try:
            token = self._get_token()
            
            url = f"https://open.feishu.cn/open-apis/bitable/v1/apps/{Config.FEISHU_APP_TOKEN}/tables/{Config.FEISHU_TABLE_ID}/records"
            
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json"
            }
            
            # ⭐ 三字段专用
            data = {
                "fields": {
                    "发票名称": str(invoice_data.get("seller", "未知商家")),
                    "金额": float(invoice_data.get("amount", 0)),
                    "分类": [str(invoice_data.get("category", "其他"))]
                }
            }
            
            print("\n📤 正在保存到飞书...")
            print(f"   发票名称: {data['fields']['发票名称']}")
            print(f"   金额: ¥{data['fields']['金额']}")
            print(f"   分类: {data['fields']['分类']}")
            
            response = requests.post(url, headers=headers, json=data, timeout=15)
            result = response.json()
            
            if Config.DEBUG_MODE:
                print(f"[调试] 飞书响应: {json.dumps(result, indent=2, ensure_ascii=False)}")
            
            if result.get("code") == 0:
                record_id = result.get('data', {}).get('record', {}).get('record_id', '')
                print(f"\n✅ 保存成功！记录ID: {record_id}")
                return {"success": True, "record_id": record_id}
            else:
                error_msg = result.get('msg', '未知错误')
                print(f"\n❌ 保存失败: {error_msg}")
                return {"success": False, "error": error_msg}
                
        except Exception as e:
            print(f"\n❌ 保存异常: {e}")
            return {"success": False, "error": str(e)}

# ==================== 主系统 ====================
class InvoiceSystem:
    """主系统"""
    
    def __init__(self):
        self.feishu = FeishuClient()
        self.ocr = OCREngine()
        print("✅ 系统初始化完成")
    
    def run(self):
        """运行主程序"""
        while True:
            print("\n" + "="*50)
            print("🤖 飞书发票识别系统")
            print("="*50)
            print("1. 📷 识别发票图片")
            print("2. ✏️  手动输入记录")
            print("3. 🚪 退出程序")
            print("="*50)
            
            choice = input("\n请选择 (1-3): ").strip()
            
            if choice == "1":
                self._handle_image()
            elif choice == "2":
                self._handle_manual()
            elif choice == "3":
                print("\n👋 再见！")
                break
            else:
                print("❌ 无效选择")
            
            input("\n按回车继续...")
    
    def _handle_image(self):
        """处理图片"""
        images = []
        for file in os.listdir('.'):
            if file.lower().endswith(('.jpg', '.jpeg', '.png', '.bmp', '.gif')):
                images.append(file)
        
        if not images:
            print("\n📭 没有找到图片文件")
            return
        
        print(f"\n📂 找到 {len(images)} 张图片:")
        for i, img in enumerate(images, 1):
            print(f"  {i}. {img}")
        
        try:
            idx = int(input(f"\n选择图片编号 (1-{len(images)}): ")) - 1
            if 0 <= idx < len(images):
                self._process_single_image(images[idx])
            else:
                print("❌ 编号无效")
        except:
            print("❌ 输入错误")
    
    def _process_single_image(self, image_path):
        """处理单张图片"""
        print(f"\n📷 处理图片: {image_path}")
        
        # 预处理图片
        processed_path = self._preprocess_image(image_path)
        
        # OCR识别
        print("\n🔍 正在识别...")
        invoice_data = self.ocr.recognize(processed_path)
        
        # 显示结果
        print("\n" + "="*50)
        print("✅ 识别结果")
        print("="*50)
        print(f"商家名称: {invoice_data['seller']}")
        print(f"发票金额: ¥{invoice_data['amount']}")
        print(f"费用分类: {invoice_data['category']}")
        print(f"数据来源: {invoice_data['source']}")
        print("="*50)
        
        # 确认保存
        confirm = input("\n保存到飞书? (y/n): ").strip().lower()
        if confirm == 'y':
            result = self.feishu.save_invoice(invoice_data)
            if result["success"]:
                print("🎉 操作完成！")
    
    def _handle_manual(self):
        """手动输入"""
        print("\n✏️ 手动输入")
        
        seller = input("商家名称: ").strip()
        if not seller:
            print("❌ 商家名称不能为空")
            return
        
        amount = input("金额(元): ").strip()
        if not self._is_valid_amount(amount):
            print("❌ 请输入有效的金额")
            return
        
        # 显示分类选项
        print("\n📊 请选择分类:")
        categories = ["餐饮", "交通", "差旅", "办公", "采购", "其他"]
        for i, cat in enumerate(categories, 1):
            print(f"  {i}. {cat}")
        
        # 获取用户选择的分类
        try:
            cat_choice = int(input(f"选择分类 (1-{len(categories)}): ")) - 1
            if 0 <= cat_choice < len(categories):
                category = categories[cat_choice]
            else:
                print("⚠️ 选择无效，使用自动分类")
                parser = InvoiceParser()
                category = parser._auto_classify(seller)
        except:
            print("⚠️ 输入错误，使用自动分类")
            parser = InvoiceParser()
            category = parser._auto_classify(seller)
        
        invoice_data = {
            "seller": seller,
            "amount": amount,
            "category": category,
            "source": "手动输入"
        }
        
        print("\n" + "="*50)
        print("✅ 输入内容")
        print("="*50)
        print(f"商家名称: {invoice_data['seller']}")
        print(f"发票金额: ¥{invoice_data['amount']}")
        print(f"费用分类: {invoice_data['category']}")
        print("="*50)
        
        confirm = input("\n保存到飞书? (y/n): ").strip().lower()
        if confirm == 'y':
            result = self.feishu.save_invoice(invoice_data)
            if result["success"]:
                print("🎉 操作完成！")
    
    def _preprocess_image(self, image_path):
        """图片预处理"""
        try:
            img = Image.open(image_path)
            
            # 调整大小
            if max(img.size) > Config.MAX_IMAGE_SIZE:
                scale = Config.MAX_IMAGE_SIZE / max(img.size)
                new_size = (int(img.size[0] * scale), int(img.size[1] * scale))
                img = img.resize(new_size, Image.Resampling.LANCZOS)
            
            # 增强对比度
            if img.mode != 'RGB':
                img = img.convert('RGB')
            
            enhancer = ImageEnhance.Contrast(img)
            img = enhancer.enhance(1.3)
            
            processed_path = image_path.replace('.', '_processed.')
            if processed_path == image_path:
                processed_path = image_path + '_processed.jpg'
            
            img.save(processed_path, 'JPEG', quality=95)
            print(f"✅ 图片预处理完成")
            
            return processed_path
            
        except Exception as e:
            print(f"⚠️ 预处理失败: {e}")
            return image_path
    
    def _is_valid_amount(self, amount_str):
        """验证金额"""
        try:
            amount = float(amount_str)
            return amount > 0
        except:
            return False

# ==================== 启动程序 ====================
if __name__ == "__main__":
    # 检查依赖
    try:
        from PIL import Image, ImageEnhance
    except ImportError:
        print("⚠️ 正在安装PIL库...")
        os.system("pip install Pillow")
        from PIL import Image, ImageEnhance
    
    try:
        import requests
    except ImportError:
        print("⚠️ 正在安装requests库...")
        os.system("pip install requests")
        import requests
    
    print("\n" + "="*70)
    print("🚀 飞书发票识别系统启动中...")
    print("="*70)
    
    try:
        system = InvoiceSystem()
        system.run()
    except KeyboardInterrupt:
        print("\n\n👋 用户中断")
    except Exception as e:
        print(f"\n💥 系统错误: {e}")
        input("按回车退出...")