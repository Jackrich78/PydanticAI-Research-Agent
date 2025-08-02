"""Simplified Research Agent with truthful error handling."""

import logging
from typing import List, Optional
import httpx
from pydantic_ai import Agent, RunContext

from .dependencies import ResearchAgentDependencies
from .dependencies import EmailAgentDependencies
from .models import SearchResult, SearchQuery, EmailDraft
from .email_agent import email_agent
from .providers import get_llm_model
from .settings import settings

# Configure logging
logger = logging.getLogger(__name__)

# Simplified research agent with truthful system prompt
research_agent = Agent(
    get_llm_model(),
    deps_type=ResearchAgentDependencies,
    system_prompt="""You are a truthful research assistant. You MUST be completely honest about what actually happens.

Your capabilities:
1. Search the web using Brave Search API
2. Delegate email creation to the email agent

CRITICAL RULES:
- ONLY claim success when operations actually succeed
- If a tool fails, you MUST report the failure honestly
- NEVER claim to have sent emails unless they were actually sent
- NEVER claim to have created drafts unless they were actually created
- If credentials are missing, report this clearly
- Be helpful but always truthful about what you can and cannot do

When tools fail, explain what went wrong and suggest solutions."""
)


@research_agent.tool
async def search_web(
    ctx: RunContext[ResearchAgentDependencies], 
    query: str,
    max_results: int = 10
) -> str:
    """Search the web using Brave Search API."""
    
    try:
        # Validate query
        search_query = SearchQuery(query=query, max_results=max_results)
        
        # Prepare request
        deps = ctx.deps
        url = "https://api.search.brave.com/res/v1/web/search"
        
        params = {
            "q": search_query.query,
            "count": min(search_query.max_results, settings.max_search_results),
            "format": "json",
            "safesearch": "moderate"
        }
        
        headers = {
            "Accept": "application/json",
            "X-Subscription-Token": deps.brave_api_key
        }
        
        # Make request
        async with httpx.AsyncClient(timeout=settings.request_timeout) as client:
            response = await client.get(url, params=params, headers=headers)
            response.raise_for_status()
            
            data = response.json()
            web_results = data.get("web", {}).get("results", [])
            
            if not web_results:
                return f"SEARCH RESULT: No results found for '{query}'"
            
            # Format results simply
            formatted_results = [f"Found {len(web_results)} results for '{query}':\n"]
            
            for i, item in enumerate(web_results[:search_query.max_results], 1):
                formatted_results.append(f"{i}. {item.get('title', 'No title')}")
                formatted_results.append(f"   {item.get('description', 'No description')}")
                formatted_results.append(f"   URL: {item.get('url', '')}\n")
            
            return "SEARCH SUCCESS: " + "\n".join(formatted_results)
            
    except httpx.HTTPStatusError as e:
        error_msg = f"SEARCH FAILED: HTTP {e.response.status_code}"
        if e.response.status_code == 401:
            error_msg += " - Invalid API key. Check your Brave API configuration."
        elif e.response.status_code == 429:
            error_msg += " - Rate limit exceeded. Try again later."
        logger.error(error_msg)
        return error_msg
        
    except Exception as e:
        error_msg = f"SEARCH FAILED: {str(e)}"
        logger.error(error_msg)
        return error_msg


@research_agent.tool
async def create_email_draft(
    ctx: RunContext[ResearchAgentDependencies],
    research_findings: str,
    recipients: List[str],
    subject: str,
    email_purpose: str = "sharing research findings",
    tone: str = "professional"
) -> str:
    """Create an email draft in Gmail based on research findings."""
    
    try:
        # Create email dependencies
        email_deps = EmailAgentDependencies.from_settings()
        
        # Use the email agent to generate email content
        email_prompt = f"""Create a {tone} email about: {email_purpose}

Research findings to include:
{research_findings}

Recipients: {', '.join(recipients)}
Subject: {subject}

Please create a well-structured email that incorporates these research findings."""

        # Run the email agent to generate the draft
        result = await email_agent.run(
            email_prompt,
            deps=email_deps
        )
        
        # Extract EmailDraft from result
        if hasattr(result, 'output') and isinstance(result.output, EmailDraft):
            email_draft = result.output
            # Ensure recipients are set correctly
            email_draft.to = recipients
            email_draft.subject = subject
        else:
            # Create EmailDraft from string result if needed
            email_draft = EmailDraft(
                to=recipients,
                subject=subject,
                body=str(result.output if hasattr(result, 'output') else result),
                cc=[],
                bcc=[]
            )
        
        # Create the actual Gmail draft by running the email agent again with the draft
        draft_prompt = f"""Please create a Gmail draft with the following details:
        To: {', '.join(email_draft.to)}
        Subject: {email_draft.subject}
        Body: {email_draft.body}
        """
        
        # Use the email agent to create the actual draft
        draft_result = await email_agent.run(draft_prompt, deps=email_deps)
        return f"EMAIL DRAFT CREATED: {draft_result.output if hasattr(draft_result, 'output') else str(draft_result)}"
        
    except Exception as e:
        error_msg = f"EMAIL DRAFT FAILED: {str(e)}"
        logger.error(error_msg)
        return error_msg


# External function for testing
async def test_research_with_missing_credentials(query: str) -> str:
    """Test function to verify truthful behavior with missing credentials."""
    
    try:
        deps = ResearchAgentDependencies(brave_api_key=settings.brave_api_key)
        
        result = await research_agent.run(
            f"""Search for information about '{query}' and then create an email draft for test@example.com about your findings.""",
            deps=deps
        )
        
        return result.output if hasattr(result, 'output') else str(result)
        
    except Exception as e:
        return f"Test failed: {e}"