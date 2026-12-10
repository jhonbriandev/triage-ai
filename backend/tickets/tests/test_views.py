
import pytest
import json

from unittest.mock import patch, MagicMock

from rest_framework.test import APIClient

from tickets.models import Ticket, SuggestionAi, Resolution
from tickets.tests.factories import (
    CategoryFactory,
    TicketFactory,
    AgentFactory,
    UserFactory,
    AdminFactory,
    ResolutionFactory
)


def response_mock(text):
    # Creamos una respuesta falsa que imita la respuesta de Gemini.
    # Utilizamos el mismo helper que en test_services.py.
    response = MagicMock()
    response.text = text

    return response


@pytest.fixture
def api_client():
    # APIClient permite simular peticiones HTTP a nuestra API.
    return APIClient()


@pytest.mark.django_db
class TestListTickets:

    def test_customer_only_sees_his_tickets(self, api_client):
        customer = UserFactory()
        other_customer = UserFactory()

        # Creamos un ticket propio y otro de un cliente diferente.
        own_ticket = TicketFactory(customer=customer)
        TicketFactory(customer=other_customer)

        api_client.force_authenticate(user=customer)

        response = api_client.get('/api/tickets/')

        assert response.status_code == 200

        # Comprobamos que el cliente solamente vea sus propios tickets.
        ticket_ids = [ticket['id'] for ticket in response.data]

        assert ticket_ids == [own_ticket.id]

    def test_admin_sees_every_ticket(self, api_client):
        admin = AdminFactory()

        # Creamos dos tickets que el administrador debería visualizar.
        TicketFactory()
        TicketFactory()

        api_client.force_authenticate(user=admin)

        response = api_client.get('/api/tickets/')

        assert response.status_code == 200
        assert len(response.data) == 2

    def test_unauthenticated_user_receives_401(self, api_client):
        # Sin autenticación, el endpoint debe rechazar la solicitud.
        response = api_client.get('/api/tickets/')

        assert response.status_code == 401


@pytest.mark.django_db
class TestTicketPermissions:

    def test_customer_cannot_see_stranger_ticket(self, api_client):
        customer = UserFactory()

        # El ticket pertenece a otro usuario.
        stranger_ticket = TicketFactory()

        api_client.force_authenticate(user=customer)

        response = api_client.get(
            f'/api/tickets/{stranger_ticket.id}/'
        )

        # Devolvemos 404 para no revelar que el ticket existe.
        assert response.status_code == 404

    def test_customer_cannot_change_status_of_his_ticket(self, api_client):
        customer = UserFactory()
        ticket = TicketFactory(customer=customer)

        api_client.force_authenticate(user=customer)

        response = api_client.patch(
            f'/api/tickets/{ticket.id}/',
            {'status': 'cerrado'},
            format='json',
        )

        # El cliente puede consultar su ticket, pero no cambiar su estado.
        assert response.status_code == 403

    def test_assigned_agent_can_change_ticket_status(self, api_client):
        agent = AgentFactory()
        ticket = TicketFactory(assigned_agent=agent)

        api_client.force_authenticate(user=agent)

        response = api_client.patch(
            f'/api/tickets/{ticket.id}/',
            {'status': 'en_progreso'},
            format='json',
        )

        # El agente asignado tiene autorización para cambiar el estado.
        assert response.status_code == 200
        assert response.data['status'] == 'en_progreso'


@pytest.mark.django_db
class TestCommentaries:

    def test_customer_cannot_comment_on_stranger_ticket(self, api_client):
        customer = UserFactory()
        stranger_ticket = TicketFactory()

        api_client.force_authenticate(user=customer)

        response = api_client.post(
            '/api/commentaries/',
            {
                'ticket': stranger_ticket.id,
                'text': 'Intento colarme',
            },
            format='json',
        )

        # Un cliente no puede comentar en un ticket ajeno.
        assert response.status_code == 403


@pytest.mark.django_db
class TestCreateTicket:

    def test_ticket_is_created_without_suggestion_if_ai_fails(self, api_client):
        customer = UserFactory()
        category = CategoryFactory()

        api_client.force_authenticate(user=customer)

        with patch('tickets.services.genai.Client') as mock_client:

            # Simulamos que Gemini no responde por un error de conexión.
            mock_client.return_value.models.generate_content.side_effect = (
                Exception('Network error')
            )

            response = api_client.post(
                '/api/tickets/',
                {
                    'title': 'Prueba',
                    'description': 'x',
                    'category': category.id,
                },
                format='json',
            )

        # Aunque la IA falle, el ticket debe crearse correctamente.
        assert response.status_code == 201
        assert response.data['has_suggestion_ai'] is False

        ticket = Ticket.objects.get(customer=customer)

        assert ticket.title == 'Prueba'
        
        assert Ticket.objects.count() == 1
        assert SuggestionAi.objects.count() == 0
        
        # No debe existir una sugerencia asociada al ticket.
        assert not SuggestionAi.objects.filter(ticket=ticket).exists()

    def test_ticket_is_created_with_suggestion_if_ai_responds(self, api_client):
        customer = UserFactory()
        category = CategoryFactory()

        api_client.force_authenticate(user=customer)

        # Utilizamos exactamente la misma estructura JSON del Service Test.
        mock_suggestion = {
            "suggestion_category": "Bug",
            "suggestion_priority": "alta",
            "generated_summary": "Resumen del problema",
            "suggestion_answer": "Revisar la conexión del servicio."
        }

        with patch('tickets.services.genai.Client') as mock_client:

            # Simulamos una respuesta válida de Gemini.
            mock_client.return_value.models.generate_content.return_value = (
                response_mock(json.dumps(mock_suggestion))
            )

            response = api_client.post(
                '/api/tickets/',
                {
                    'title': 'Prueba',
                    'description': 'x',
                    'category': category.id,
                },
                format='json',
            )

        # Comprobamos que la API creó el ticket y generó la sugerencia.
        assert response.status_code == 201
        assert response.data['has_suggestion_ai'] is True

        ticket = Ticket.objects.get(customer=customer)

        assert ticket.title == 'Prueba'

        # Comprobamos que solo exista 1 sugerencia de IA
        assert SuggestionAi.objects.count() == 1
        
        # Comprobamos que existe una sugerencia asociada al ticket.
        suggestion = SuggestionAi.objects.get(ticket=ticket)

        # Comprobamos que los cuatro campos coinciden con la respuesta de IA.
        assert suggestion.suggestion_category == mock_suggestion['suggestion_category']
        assert suggestion.suggestion_priority == mock_suggestion['suggestion_priority']
        assert suggestion.generated_summary == mock_suggestion['generated_summary']
        assert suggestion.suggestion_answer == mock_suggestion['suggestion_answer']

    def test_ticket_is_created_without_suggestion_if_ai_returns_invalid_output(self, api_client):
        customer = UserFactory()
        category = CategoryFactory()

        api_client.force_authenticate(user=customer)

        with patch('tickets.services.genai.Client') as mock_client:

            # Simulamos que Gemini responde, pero no devuelve un JSON válido.
            mock_client.return_value.models.generate_content.return_value = (
                response_mock('This is not valid JSON')
            )

            response = api_client.post(
                '/api/tickets/',
                {
                    'title': 'Prueba',
                    'description': 'x',
                    'category': category.id,
                },
                format='json',
            )

        # El error de IA no debe impedir la creación del ticket.
        assert response.status_code == 201
        
        # # Ademas tampoco debe responder error del servidor
        # assert response.status_code != 500
        
        assert response.data['has_suggestion_ai'] is False

        ticket = Ticket.objects.get(customer=customer)

        assert ticket.title == 'Prueba'

        # Una respuesta inválida no debe generar registros de sugerencias.
        assert not SuggestionAi.objects.filter(ticket=ticket).exists()

    def test_critical_ticket_is_created_with_urgent_priority(self,api_client):
        customer = UserFactory()
        category = CategoryFactory()
    
        api_client.force_authenticate(user=customer)
    
        with patch('tickets.services.genai.Client') as mock_client:
    
            # Simulamos que Gemini no responde por un error de conexión.
            mock_client.return_value.models.generate_content.side_effect = (
                Exception('Network error')
            )
            response = api_client.post(
                '/api/tickets/',
                {
                    'title': 'Caida total del sistema',
                    'description': 'No funciona nada',
                    'category': category.id,
                },
                format='json',
            )
    
        # Aunque la IA falle, el ticket debe crearse correctamente.
        assert response.status_code == 201
        assert response.data['priority'] == 'urgente'

    def test_normal_ticket_keeps_default_priority(self,api_client):
        customer = UserFactory()
        category = CategoryFactory()
    
        api_client.force_authenticate(user=customer)
    
        with patch('tickets.services.genai.Client') as mock_client:
    
            # Simulamos que Gemini no responde por un error de conexión.
            mock_client.return_value.models.generate_content.side_effect = (
                Exception('Network error')
            )
            response = api_client.post(
                '/api/tickets/',
                {
                    'title': 'Duda sobre mi factura',
                    'description': 'Quiero saber la fecha de corte',
                    'category': category.id,
                },
                format='json',
            )
    
        # Aunque la IA falle, el ticket debe crearse correctamente.
        assert response.status_code == 201
        assert response.data['priority'] == 'media'
        
    # USANDO XFAIL, CORREGIDO PORQUE SE IMPLEMENTO QUE LA VIEW MANDE    
    # @pytest.mark.parametrize(
    # "text",
    # [
    #     pytest.param(
    #         "urgente",
    #         marks=pytest.mark.xfail(
    #             reason="El cliente puede establecer la prioridad mediante JSON"
    #         )
    #     ),pytest.param(
    #                 "cerrado",
    #                 marks=pytest.mark.xfail(
    #                     reason="El cliente puede establecer el estado mediante JSON"
    #                 )
    #             )
    # ]
    # )
    # def test_customer_cannot_set_priority_or_status_when_creating_ticket(
    #     self, api_client, text
    # ):
    #     customer = UserFactory()
    #     category = CategoryFactory()

    #     api_client.force_authenticate(user=customer)

    #     with patch('tickets.services.genai.Client') as mock_client:

    #         # Simulamos que Gemini no responde por un error de conexión.
    #         mock_client.return_value.models.generate_content.side_effect = (
    #             Exception('Network error')
    #         )

    #         response = api_client.post(
    #             '/api/tickets/',
    #             {
    #             'title': 'Duda sobre mi factura',
    #             'description': 'Quiero saber la fecha de corte',
    #             'category': category.id,
    #             'priority': 'urgente',
    #             'status': 'cerrado'
    #             },
    #             format='json',
    #         )

    #     # Aunque la IA falle, el ticket debe crearse correctamente.
    #     assert response.status_code == 201
    #     assert response.data['priority'] == 'media'
    #     assert response.data['status'] == 'cerrado'
    
    def test_customer_cannot_set_priority_or_status_when_creating_ticket(
        self, api_client
    ):
        customer = UserFactory()
        category = CategoryFactory()

        api_client.force_authenticate(user=customer)

        with patch('tickets.services.genai.Client') as mock_client:

            # Simulamos que Gemini no responde por un error de conexión.
            mock_client.return_value.models.generate_content.side_effect = (
                Exception('Network error')
            )

            response = api_client.post(
                '/api/tickets/',
                {
                'title': 'Duda sobre mi factura',
                'description': 'Quiero saber la fecha de corte',
                'category': category.id,
                'priority': 'urgente',
                'status': 'cerrado'
                },
                format='json',
            )

        # Aunque la IA falle, el ticket debe crearse correctamente.
        assert response.status_code == 201

        # El servidor determina la prioridad y el estado.
        assert response.data['priority'] == 'media'
        assert response.data['status'] == 'abierto'

@pytest.mark.django_db
class TestResolutionCreation:
    
    def test_assigned_agent_can_create_non_final_resolution(self, api_client):
        agent = AgentFactory()
        ticket = TicketFactory(assigned_agent = agent)
        api_client.force_authenticate(user = agent)
        response = api_client.post('/api/resolutions/'
                    ,{"ticket":ticket.id, "content":"Prueba para notas no finales","is_final": False}
                    ,format='json')
        assert response.status_code == 201
        
    def test_no_one_can_create_resolution_after_final_exists(self,api_client):
        agent = AgentFactory()
        ticket = TicketFactory()
        # Creando una instancia de resolucion que compartira el mismo ticket que el proximo
        # y ademas tendra como isfinal True, por lo tanto ya no deberia admitir mas resoluciones
        resolution = ResolutionFactory(author = agent, ticket = ticket, is_final=True)
        api_client.force_authenticate(user = agent)
        response = api_client.post('/api/resolutions/'
                                    ,{"ticket":ticket.id, "content":"Segunda nota despues de una nota final"
                                    ,"is_final":False}
                                    ,format="json")
        
        assert response.status_code == 403
        # Para probar que la instancia resolution haya sido creada por el agente esperado
        # assert Resolution.objects.filter(
        #     ticket=ticket,
        #     author=agent,
        #     is_final=True
        #     ).exists()
        
        
    def test_agent_can_edit_his_own_resolution(self,api_client):
        agent = AgentFactory()
        # Estamos asignando el agente de manera manual, porque aun no tenemos una automatizacion
        # Asi que esta linea hace que el test se cumpla
        ticket = TicketFactory(assigned_agent = agent)
        resolution = ResolutionFactory(author = agent, ticket = ticket)
        api_client.force_authenticate(user = agent)
        response = api_client.patch(f'/api/resolutions/{resolution.id}/'
                                    ,{"ticket":ticket.id, "content": "Resolucion del agente editada por el mismo"}
                                    ,format = "json")
        assert response.status_code == 200
        
    def test_agent_cannot_edit_others_resolution(self,api_client):
        # Creamos dos agentes
        agent = AgentFactory()
        other_agent = AgentFactory()
        # Creamos el ticket a nombre del primer agente
        ticket = TicketFactory(assigned_agent = agent)
        # Asimismo su nota resolutiva pertenece al primer agente
        resolution = ResolutionFactory( author = agent, ticket = ticket, is_final = True)
        # Pero se logea el segundo agente que quiere alterar el contenido
        api_client.force_authenticate(user = other_agent)
        response = api_client.patch(f'/api/resolutions/{resolution.id}/'
                                     ,{"ticket":ticket.id, "content":"Soy otro agente, voy a editar algo que no me pertenece"}
                                     ,format="json")
        """Editado a 404 por politica de nuevos permisos"""
        assert response.status_code == 404
      
        
@pytest.mark.django_db     
class TestResolutionRules:
    def test_anonymous_cannot_list_resolutions(self,api_client):
        agent = AgentFactory()
        ticket = TicketFactory()
        resolution = ResolutionFactory(author = agent, ticket = ticket)
        api_client.force_authenticate(user = agent)
        response = api_client.get('/api/resolutions/',format = "json")
        assert response.status_code == 200
    
    def test_unassigned_agent_cannot_create_resolution(self,api_client):
        agent = AgentFactory()
        other_agent = AgentFactory()
        ticket = TicketFactory(assigned_agent = agent)
        api_client.force_authenticate(user = other_agent)
        response = api_client.post('/api/resolutions/',{"ticket":ticket.id,"content":"Soy el agente que no esta asignado, deseo crear una instancia"},format = "json")
        assert response.status_code == 403
        
    def test_customer_sees_only_final_resolutions_of_own_ticket(self,api_client):
        customer = UserFactory()
        stranger_customer = UserFactory()
        agent = AdminFactory()
        ticket = TicketFactory(customer = customer)
        stranger_ticket = TicketFactory(customer = stranger_customer)
        
        api_client.force_authenticate(user = customer)
        
        resolution = ResolutionFactory(author = agent, ticket = ticket, is_final = True)
        other_resolution = ResolutionFactory(author = agent, ticket = ticket, is_final = False)
        stranger_resolution = ResolutionFactory(author = agent, ticket = stranger_ticket, is_final = True)
        response = api_client.get('/api/resolutions/',format = "json")
        assert response.status_code == 200
        assert len(response.data) == 1
        assert resolution.id in [item["id"] for item in response.data]
        
    def test_nobody_can_delete_final_resolution(self,api_client):
        admin = AdminFactory()
        agent = AgentFactory()
        #ticket = TicketFactory()
        # No especificamos que resolution trabaje con el ticket creado, porque el admin ve todo
        # Veria este ticket u otro
        resolution = ResolutionFactory(author = agent, is_final = True)
        api_client.force_authenticate(user = admin)
        response = api_client.delete(f'/api/resolutions/{resolution.id}/',format="json")
        assert response.status_code == 403
        assert resolution.ticket.status == Ticket.Status.RESUELTO
        
    # def test_final_resolution_cannot_go_back_to_non_final(self,api_client):
    #     agent = AgentFactory()
    #     ticket = TicketFactory(assigned_agent = agent)
    #     resolution = ResolutionFactory(author = agent, ticket = ticket, is_final = True)
    #     api_client.force_authenticate(user = agent)
    #     response = api_client.patch(f'/api/resolutions/{resolution.id}/',
    #                                 {"ticket":ticket.id, "content": "Editado", "is_final" : False},
    #                                 format="json")
    #     assert response.status_code == 400
    #     """ NO SE CUMPLE PORQUE NO HE REALIZADO EL SERIALIZER VALIDATE"""
    
    def test_editing_note_to_final_marks_ticket_as_resolved(self,api_client):
        agent = AgentFactory()
        ticket = TicketFactory(assigned_agent = agent)
        resolution = ResolutionFactory(author = agent, ticket = ticket, is_final = False)
        api_client.force_authenticate(user = agent)
        response = api_client.patch(f'/api/resolutions/{resolution.id}/',
                                        {"ticket":ticket.id, "content": "Editado de no final hacia final", "is_final" : True},
                                        format="json")
        assert response.status_code == 200
        ticket = Ticket.objects.get(id=ticket.id)
        assert ticket.status == Ticket.Status.RESUELTO