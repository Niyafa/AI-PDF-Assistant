import os
from dotenv import load_dotenv
from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_google_genai import GoogleGenerativeAIEmbeddings, ChatGoogleGenerativeAI
from langchain_community.vectorstores import FAISS 

load_dotenv()

# .env ஃபைலில் உள்ள Variable பெயரை மட்டும் கொடுக்க வேண்டும்
api_key = os.getenv("GOOGLE_API_KEY")

embeddings = GoogleGenerativeAIEmbeddings(
    model="models/text-embedding-004",
    google_api_key=api_key
)

llm = ChatGoogleGenerativeAI(
    model="gemini-1.5-flash",
    google_api_key=api_key,
    temperature=0.3
)

def process_pdf(file_path: str):
    loader = PyPDFLoader(file_path)
    docs = loader.load()
    
    text_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)
    chunks = text_splitter.split_documents(docs)
    
    vectorstore = FAISS.from_documents(chunks, embeddings)
    vectorstore.save_local("faiss_index")
    return len(chunks)

def answer_question(question: str):
    if not os.path.exists("faiss_index"):
        return {"error": "முதலில் ஒரு PDF கோப்பை பதிவேற்றம் செய்யவும்!"}
        
    vectorstore = FAISS.load_local("faiss_index", embeddings, allow_dangerous_deserialization=True)
    docs = vectorstore.similarity_search(question, k=3)
    
    context = "\n\n".join([f"(பக்கம் {doc.metadata.get('page', 0) + 1}): {doc.page_content}" for doc in docs])
    
    prompt = f"""
    You are an AI PDF Assistant. Answer the user question based ONLY on the following context.
    If the answer is not in the context, say "இந்த PDF கோப்பில் இதற்கான தகவல் இல்லை."

    Context from PDF:
    {context}

    Question: {question}
    Answer:
    """
    
    response = llm.invoke(prompt)
    citations = [{"page": doc.metadata.get("page", 0) + 1, "text": doc.page_content[:150]} for doc in docs]
    
    return {
        "answer": response.content,
        "citations": citations
    }
